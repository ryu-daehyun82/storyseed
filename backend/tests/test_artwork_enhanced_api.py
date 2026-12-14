import os
import tempfile
from io import BytesIO
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from PIL import Image

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_artwork_enhanced.db")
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

from app.core.storage import ImmutableKeyError
from app.models.creation import Artwork
import app.api.artworks as artworks_module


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
        if not key.startswith("derived/"):
            raise ImmutableKeyError("only derived/ keys can be deleted")
        self.objects.pop(key, None)

    def ensure_bucket(self):
        pass


@pytest.fixture(autouse=True)
def use_storage_db():
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(artworks_module, "get_storage", lambda: fake)
    return fake


def make_png(color=(255, 0, 0)):
    """PNG 이미지를 바이트로 생성합니다."""
    img = Image.new("RGB", (1, 1), color=color)
    bio = BytesIO()
    img.save(bio, format="PNG")
    bio.seek(0)
    return bio.getvalue()


def register_user(email, password="password123", display_name="TestUser"):
    """사용자를 등록하고 로그인하여 access_token을 반환합니다."""
    register_response = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": display_name,
            "consent_child_data": True,
        },
    )
    assert register_response.status_code == 201

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login_response.status_code == 200
    return login_response.json()["access_token"]


def create_child(token, nickname="TestChild"):
    """자녀를 생성하고 child_id를 반환합니다."""
    resp = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token}"},
        json={"nickname": nickname, "birth_year_month": "2019-05-01"},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def create_project(token, child_id, title_hint=None, artwork_mode=None):
    """프로젝트를 생성합니다."""
    payload = {"title_hint": title_hint}
    if artwork_mode is not None:
        payload["artwork_mode"] = artwork_mode
    resp = client.post(
        f"/api/v1/children/{child_id}/projects/",
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
    )
    assert resp.status_code == 201
    return resp.json()


def upload_artwork(token, project_id, png_bytes):
    """작품을 업로드합니다."""
    resp = client.post(
        f"/api/v1/projects/{project_id}/artworks/",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", ("test.png", png_bytes, "image/png"))],
    )
    assert resp.status_code == 201
    return resp.json()


def seed_enhanced_key(artwork_id, child_id):
    """artwork의 understanding에 enhanced_key를 설정합니다(새 dict 재할당 필수)."""
    db = TestingSessionLocal()
    try:
        artwork = db.query(Artwork).filter(Artwork.id == artwork_id).first()
        assert artwork is not None
        enhanced_key = f"derived/{child_id}/artworks/{artwork_id}/enhanced.png"
        artwork.understanding = {"enhanced_key": enhanced_key}
        db.commit()
    finally:
        db.close()


class TestArtworkEnhancedApi:
    """원화 보정 결과 노출 API 테스트"""

    def test_list_artworks_includes_enhanced_url(self):
        """understanding에 enhanced_key가 있으면 enhanced_url이 반환됩니다."""
        token = register_user("enh1@test.com")
        child_id = create_child(token)
        project_id = create_project(token, child_id)["id"]

        artworks = upload_artwork(token, project_id, make_png((255, 0, 0)))
        assert len(artworks) >= 1
        artwork_id = artworks[0]["id"]

        seed_enhanced_key(artwork_id, child_id)

        resp = client.get(
            f"/api/v1/projects/{project_id}/artworks/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        items = resp.json()
        found = next((a for a in items if a["id"] == artwork_id), None)
        assert found is not None
        assert found["enhanced_url"] is not None
        assert "derived/" in found["enhanced_url"]
        assert "enhanced.png" in found["enhanced_url"]

    def test_list_artworks_enhanced_url_none_when_absent(self):
        """understanding이 없으면 enhanced_url은 None입니다."""
        token = register_user("enh2@test.com")
        child_id = create_child(token)
        project_id = create_project(token, child_id)["id"]

        artworks = upload_artwork(token, project_id, make_png((0, 255, 0)))
        artwork_id = artworks[0]["id"]

        resp = client.get(
            f"/api/v1/projects/{project_id}/artworks/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        found = next((a for a in resp.json() if a["id"] == artwork_id), None)
        assert found is not None
        assert found["enhanced_url"] is None

    def test_compare_endpoint_ready_and_pending(self):
        """보정본이 없으면 pending, 있으면 ready 상태입니다."""
        token = register_user("enh3@test.com")
        child_id = create_child(token)
        project_id = create_project(token, child_id)["id"]

        artworks = upload_artwork(token, project_id, make_png((0, 0, 255)))
        artwork_id = artworks[0]["id"]

        resp = client.get(
            f"/api/v1/projects/{project_id}/artworks/{artwork_id}/compare",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "pending"
        assert data["enhanced_url"] is None
        assert data["original_url"] is not None

        seed_enhanced_key(artwork_id, child_id)

        resp = client.get(
            f"/api/v1/projects/{project_id}/artworks/{artwork_id}/compare",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ready"
        assert data["enhanced_url"] is not None
        assert "derived/" in data["enhanced_url"]

    def test_compare_other_user_404(self):
        """타인의 프로젝트 비교 요청은 404입니다."""
        token1 = register_user("enh4a@test.com")
        token2 = register_user("enh4b@test.com")

        child_id = create_child(token1)
        project_id = create_project(token1, child_id)["id"]

        artworks = upload_artwork(token1, project_id, make_png((255, 255, 0)))
        artwork_id = artworks[0]["id"]

        resp = client.get(
            f"/api/v1/projects/{project_id}/artworks/{artwork_id}/compare",
            headers={"Authorization": f"Bearer {token2}"},
        )
        assert resp.status_code == 404

    def test_create_project_artwork_mode_saved_and_default(self):
        """artwork_mode는 저장되며, 생략하면 기본값 'both'입니다."""
        token = register_user("enh5@test.com")
        child_id = create_child(token)

        assert create_project(token, child_id, artwork_mode="preserve")["artwork_mode"] == "preserve"
        assert create_project(token, child_id)["artwork_mode"] == "both"

    def test_patch_project_artwork_mode(self):
        """PATCH로 artwork_mode를 변경할 수 있습니다."""
        token = register_user("enh6@test.com")
        child_id = create_child(token)
        project_id = create_project(token, child_id, artwork_mode="preserve")["id"]

        patch_resp = client.patch(
            f"/api/v1/projects/{project_id}",
            headers={"Authorization": f"Bearer {token}"},
            json={"artwork_mode": "enhance"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["artwork_mode"] == "enhance"

        get_resp = client.get(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert get_resp.status_code == 200
        found = next((p for p in get_resp.json() if p["id"] == project_id), None)
        assert found is not None
        assert found["artwork_mode"] == "enhance"

    def test_patch_project_invalid_mode_422(self):
        """잘못된 artwork_mode는 422를 반환합니다."""
        token = register_user("enh7@test.com")
        child_id = create_child(token)
        project_id = create_project(token, child_id)["id"]

        resp = client.patch(
            f"/api/v1/projects/{project_id}",
            headers={"Authorization": f"Bearer {token}"},
            json={"artwork_mode": "bogus"},
        )
        assert resp.status_code == 422

    def test_patch_project_other_user_404(self):
        """타인의 프로젝트 PATCH는 404입니다."""
        token1 = register_user("enh8a@test.com")
        token2 = register_user("enh8b@test.com")

        child_id = create_child(token1)
        project_id = create_project(token1, child_id)["id"]

        resp = client.patch(
            f"/api/v1/projects/{project_id}",
            headers={"Authorization": f"Bearer {token2}"},
            json={"artwork_mode": "enhance"},
        )
        assert resp.status_code == 404

    def test_create_project_lesson_saved(self):
        """교훈(lesson)이 저장되고 응답·목록 조회에 그대로 나타납니다."""
        token = register_user("lesson1@test.com")
        child_id = create_child(token)

        resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            json={
                "title_hint": "Test Project",
                "lesson": {"tags": ["나눔", "용기"], "custom": "  친구를 먼저 도와주기  "},
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["lesson"]["tags"] == ["나눔", "용기"]
        assert data["lesson"]["custom"] == "친구를 먼저 도와주기"

        project_id = data["id"]
        get_resp = client.get(
            f"/api/v1/children/{child_id}/projects/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert get_resp.status_code == 200
        project = next(p for p in get_resp.json() if p["id"] == project_id)
        assert project["lesson"]["tags"] == ["나눔", "용기"]
        assert project["lesson"]["custom"] == "친구를 먼저 도와주기"

    def test_create_project_lesson_absent_when_empty(self):
        """교훈을 안 보내거나 비어 있으면 lesson은 None입니다."""
        token = register_user("lesson2@test.com")
        child_id = create_child(token)

        resp1 = client.post(
            f"/api/v1/children/{child_id}/projects/",
            json={"title_hint": "Project Without Lesson"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp1.status_code == 201
        assert resp1.json()["lesson"] is None

        resp2 = client.post(
            f"/api/v1/children/{child_id}/projects/",
            json={"title_hint": "Project With Empty Lesson", "lesson": {"tags": [], "custom": "   "}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp2.status_code == 201
        assert resp2.json()["lesson"] is None

    def test_create_project_lesson_tags_filtered_and_capped(self):
        """중복·미지정 태그는 버려지고 최대 3개까지만 저장됩니다."""
        token = register_user("lesson3@test.com")
        child_id = create_child(token)

        resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            json={
                "title_hint": "Test Filtering",
                "lesson": {"tags": ["나눔", "나눔", "정체불명", "용기", "정직", "감사"]},
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 201
        lesson = resp.json()["lesson"]
        assert lesson["tags"] == ["나눔", "용기", "정직"]
        assert "custom" not in lesson

    def test_patch_project_lesson(self):
        """PATCH로 교훈을 바꾸고, 빈 교훈이면 해제되며, custom 200자 초과는 422입니다."""
        token = register_user("lesson4@test.com")
        child_id = create_child(token)

        create_resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            json={"title_hint": "Lesson Patch Test", "lesson": {"tags": ["나눔"]}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert create_resp.status_code == 201
        project_id = create_resp.json()["id"]

        patch_resp1 = client.patch(
            f"/api/v1/projects/{project_id}",
            json={"lesson": {"tags": ["배려"], "custom": "차례 지키기"}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert patch_resp1.status_code == 200
        assert patch_resp1.json()["lesson"]["tags"] == ["배려"]
        assert patch_resp1.json()["lesson"]["custom"] == "차례 지키기"

        patch_resp2 = client.patch(
            f"/api/v1/projects/{project_id}",
            json={"lesson": {"tags": [], "custom": ""}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert patch_resp2.status_code == 200
        assert patch_resp2.json()["lesson"] is None

        patch_resp3 = client.patch(
            f"/api/v1/projects/{project_id}",
            json={"lesson": {"custom": "x" * 201}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert patch_resp3.status_code == 422
