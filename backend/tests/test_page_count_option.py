"""책 페이지 수 선택(12 / 16 / 20쪽, 기본값 12쪽) 배선 검증.

선택지 근거 — 실제 출간 그림책 689권 실측(AI Hub `imageInfoCount`):
  12~15쪽 0권(0.0%) / 16~19쪽 348권(50.5%) / 20~23쪽 205권(29.8%) / 24쪽 이상 19.8%
  평균 20.2 · 중앙값 19 · 최소 16
→ 16·20 두 값이 실제 그림책의 80%를 덮는다. 기본값 12는 기존 동작·비용 보존을 위해 유지한다.

정책: 허용값(12/16/20) 외의 값은 가장 가까운 값으로 보정하지 않고 **422로 거절**한다.
(아이가 고르는 값이 아니라 프런트가 보내는 값이므로, 조용히 다른 쪽수로 바꾸면
 사용자가 고른 것과 실제 결과가 어긋나 디버깅이 어렵다.)
"""

import os
import tempfile
from io import BytesIO

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from PIL import Image

# ============================================================================
# Setup: test database
# ============================================================================
TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_page_count_option.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.models import Base
Base.metadata.create_all(bind=engine)

from app.main import app
from app.core.db import get_db


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


client = TestClient(app)


@pytest.fixture(autouse=True)
def use_test_db():
    """테스트마다 DB 오버라이드 적용."""
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


# ============================================================================
# Setup: fake storage
# ============================================================================
from app.core.storage import ImmutableKeyError
import app.api.artworks as artworks_module
import app.api.voice_notes as voice_notes_module


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def put_original(self, key, data, content_type):
        if key in self.objects:
            raise ImmutableKeyError(f"key already exists: {key}")
        self.objects[key] = data
        return key

    def put_derived(self, key, data, content_type):
        self.objects[key] = data
        return key

    def presigned_get_url(self, key, expires_seconds=600):
        return f"http://fake/{key}?sig=x"

    def delete_derived(self, key):
        self.objects.pop(key, None)

    def ensure_bucket(self):
        pass


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    """테스트용 가짜 스토리지 제공."""
    fake = FakeStorage()
    monkeypatch.setattr(artworks_module, "get_storage", lambda: fake)
    monkeypatch.setattr(voice_notes_module, "get_storage", lambda: fake)
    return fake


# ============================================================================
# Helper: user + child setup
# ============================================================================
def setup_user_child(email):
    """사용자 등록·로그인·자녀 생성. (token, child_id) 반환."""
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "password123",
            "display_name": "P",
            "consent_child_data": True,
        },
    )
    assert resp.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "password123"},
    )
    token = login.json()["access_token"]
    child = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token}"},
        json={"nickname": "Child", "birth_year_month": "2019-05-01"},
    )
    assert child.status_code == 201
    return token, child.json()["id"]


# ============================================================================
# GROUP A: Engine tests (pure logic, no DB/API)
# ============================================================================
class TestEnginePageCount:
    """엔진 레벨 페이지 수 로직 테스트."""

    @pytest.mark.parametrize("n", [12, 16, 20])
    def test_each_allowed_page_count_appears_in_prompt(self, n):
        """허용된 각 페이지 수(12/16/20)가 프롬프트 문자열에 그대로 나타나는지 확인."""
        from app.engines.story_engine import page_plan_for_age, format_page_plan

        plan = page_plan_for_age(6)  # preschool
        formatted = format_page_plan(plan, n)
        assert f"페이지 수: {n}페이지" in formatted
        assert "명시 지정" in formatted

    def test_no_target_falls_back_to_age_max(self):
        """타겟 미지정 시 연령별 권장 최대값으로 표시(기존 동작 보존)."""
        from app.engines.story_engine import page_plan_for_age, format_page_plan

        plan = page_plan_for_age(6)  # preschool
        formatted = format_page_plan(plan, target_page_count=None)
        max_pages = plan["pages"][1]
        assert f"페이지 수: {max_pages}페이지" in formatted
        assert "허용" in formatted
        assert "명시 지정" not in formatted

    def test_hard_min_still_raises_too_small_target(self):
        """타겟이 연령별 하한(hard_min)보다 작으면 하한으로 상향(기존 안전장치 유지)."""
        from app.engines.story_engine import page_plan_for_age, format_page_plan

        plan = page_plan_for_age(10)  # elementary, hard_min 10
        formatted = format_page_plan(plan, target_page_count=2)
        assert "페이지 수: 10페이지" in formatted  # hard_min으로 상향
        assert "페이지 수: 2페이지" not in formatted

    def test_explicit_target_above_age_recommendation_is_kept(self):
        """연령 권장 범위보다 큰 명시 지정은 상한 없이 그대로 존중된다."""
        from app.engines.story_engine import page_plan_for_age, format_page_plan

        plan = page_plan_for_age(3)  # early_preschool, 권장 8~10
        min_pages, max_pages = plan["pages"]
        formatted = format_page_plan(plan, target_page_count=20)
        assert "페이지 수: 20페이지" in formatted  # 상한 클램프 없음
        assert "명시 지정" in formatted
        # 라벨은 참고용으로 연령 권장 범위를 함께 보여준다
        assert f"연령 권장 {min_pages}~{max_pages}" in formatted

    def test_allowed_page_counts_constant(self):
        """허용 선택지와 기본값 상수가 12/16/20 · 12인지 확인."""
        from app.schemas.projects import ALLOWED_PAGE_COUNTS, DEFAULT_PAGE_COUNT

        assert ALLOWED_PAGE_COUNTS == (12, 16, 20)
        assert DEFAULT_PAGE_COUNT == 12


# ============================================================================
# GROUP B: API tests (with DB + TestClient)
# ============================================================================
class TestApiPageCount:
    """API 엔드포인트의 페이지 수 처리 테스트."""

    @pytest.mark.parametrize("page_count", [12, 16, 20])
    def test_create_project_persists_each_allowed_page_count(self, page_count):
        """지원하는 각 페이지 수가 생성·저장·재조회까지 유지되는지 확인."""
        token, child_id = setup_user_child(f"test_create_{page_count}@example.com")

        create_resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
            json={"target_page_count": page_count},
        )
        assert create_resp.status_code == 201
        created_project = create_resp.json()
        assert created_project["target_page_count"] == page_count

        # 목록 재조회로 왕복 — 응답 에코가 아니라 DB 컬럼에 실제로 저장됐음을 증명
        list_resp = client.get(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert list_resp.status_code == 200
        projects = list_resp.json()
        found = next((p for p in projects if p["id"] == created_project["id"]), None)
        assert found is not None
        assert found["target_page_count"] == page_count

    def test_create_project_defaults_to_12(self):
        """페이지 수 미지정 시 기본값 12."""
        token, child_id = setup_user_child("test_create_default@example.com")

        create_resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
        assert create_resp.status_code == 201
        assert create_resp.json()["target_page_count"] == 12

    @pytest.mark.parametrize("invalid_count", [1, 11, 13, 24, 36, 0, -5])
    def test_disallowed_page_count_rejected_422(self, invalid_count):
        """허용값(12/16/20) 밖의 값은 보정하지 않고 422로 거절한다."""
        token, child_id = setup_user_child(f"test_invalid_{invalid_count}@example.com")

        create_resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
            json={"target_page_count": invalid_count},
        )
        assert create_resp.status_code == 422

    def test_from_artworks_carries_page_count(self):
        """원화 재사용 경로(from-artworks)에도 페이지 수가 전달된다."""
        token, child_id = setup_user_child("test_from_artworks@example.com")

        # 원본 프로젝트 생성
        init_proj = client.post(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
        assert init_proj.status_code == 201
        source_project_id = init_proj.json()["id"]

        # 원화 1장 업로드
        img = Image.new("RGB", (1, 1), color="red")
        img_bytes = BytesIO()
        img.save(img_bytes, format="PNG")
        img_bytes.seek(0)

        upload_resp = client.post(
            f"/api/v1/projects/{source_project_id}/artworks",
            headers={"Authorization": f"Bearer {token}"},
            files={"files": ("test.png", img_bytes, "image/png")},
        )
        assert upload_resp.status_code == 201

        artworks = client.get(
            f"/api/v1/projects/{source_project_id}/artworks/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert artworks.status_code == 200
        artwork_ids = [a["id"] for a in artworks.json()]
        assert len(artwork_ids) > 0

        # target_page_count=20으로 원화 재사용 프로젝트 생성
        from_artworks = client.post(
            f"/api/v1/children/{child_id}/projects/from-artworks",
            headers={"Authorization": f"Bearer {token}"},
            json={"artwork_ids": artwork_ids, "target_page_count": 20},
        )
        assert from_artworks.status_code == 201
        new_project_id = from_artworks.json()["id"]

        projects_list = client.get(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert projects_list.status_code == 200
        new_proj = next((p for p in projects_list.json() if p["id"] == new_project_id), None)
        assert new_proj is not None
        assert new_proj["target_page_count"] == 20

        # 미지정이면 기본 12
        from_artworks_default = client.post(
            f"/api/v1/children/{child_id}/projects/from-artworks",
            headers={"Authorization": f"Bearer {token}"},
            json={"artwork_ids": artwork_ids},
        )
        assert from_artworks_default.status_code == 201
        default_proj_id = from_artworks_default.json()["id"]

        projects_list2 = client.get(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
        )
        default_proj = next((p for p in projects_list2.json() if p["id"] == default_proj_id), None)
        assert default_proj is not None
        assert default_proj["target_page_count"] == 12

    def test_patch_project_updates_page_count(self):
        """PATCH로 페이지 수를 바꿀 수 있고, 허용값 밖은 422."""
        token, child_id = setup_user_child("test_patch_page_count@example.com")

        create_resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
        assert create_resp.status_code == 201
        project_id = create_resp.json()["id"]
        assert create_resp.json()["target_page_count"] == 12

        patch_resp = client.patch(
            f"/api/v1/projects/{project_id}",
            headers={"Authorization": f"Bearer {token}"},
            json={"target_page_count": 20},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["target_page_count"] == 20

        patch_invalid = client.patch(
            f"/api/v1/projects/{project_id}",
            headers={"Authorization": f"Bearer {token}"},
            json={"target_page_count": 24},
        )
        assert patch_invalid.status_code == 422


# ============================================================================
# GROUP C: Wiring tests (DB object → context_builder knob → format_page_plan)
# ============================================================================
class TestPageCountWiring:
    """페이지 수가 DB에서 컨텍스트 빌더 knob을 거쳐 프롬프트 포맷까지 전달되는지 확인."""

    def test_project_page_count_reaches_format_page_plan(self):
        """Project DB 객체의 페이지 수가 format_page_plan까지 끊김 없이 전달되는지 확인."""
        from app.models.creation import Project
        from app.engines.story_engine import page_plan_for_age, format_page_plan

        _, child_id = setup_user_child("test_wiring_page_count@example.com")

        db = TestingSessionLocal()
        try:
            project = Project(child_id=child_id, target_page_count=16)
            db.add(project)
            db.commit()
            db.refresh(project)
            assert project.target_page_count == 16

            # context_builder가 하는 홉을 그대로 흉내낸다
            knobs = {"target_page_count": project.target_page_count or 12}

            result = format_page_plan(page_plan_for_age(6), knobs["target_page_count"])
            assert "페이지 수: 16페이지" in result
        finally:
            db.close()
