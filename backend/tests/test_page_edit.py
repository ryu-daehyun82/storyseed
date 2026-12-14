"""쪽 텍스트 수정 — 24분짜리 생성을 다시 돌리지 않고 문장을 고친다.

지금까지 개입 지점은 아웃라인 선택 한 번뿐이었고, 그 뒤로는 손댈 방법이 없었다.
아이 이름이나 설정이 틀려도 처음부터 다시 만들어야 했다.
"""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import get_db
from app.main import app
from app.models import Base, Book, Project, Story, StoryPage

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_page_edit.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)
engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)
client = TestClient(app)


@pytest.fixture(autouse=True)
def use_db():
    prev = app.dependency_overrides.get(get_db)

    def override():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    yield
    if prev:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)


def h(token):
    return {"Authorization": f"Bearer {token}"}


def register_and_login(email):
    client.post("/api/v1/auth/register", json={
        "email": email, "password": "password123",
        "display_name": "Parent", "consent_child_data": True})
    return client.post("/api/v1/auth/login", json={
        "email": email, "password": "password123"}).json()["access_token"]


def full_token(email, basic):
    client.post("/api/v1/auth/pin", json={"pin": "1234"}, headers=h(basic))
    return client.post("/api/v1/auth/pin/verify", json={"pin": "1234"},
                       headers=h(basic)).json()["access_token"]


def make_child(token, nickname="Kiddo"):
    return client.post("/api/v1/children", json={
        "nickname": nickname, "birth_year_month": "2019-05-01"},
        headers=h(token)).json()["id"]


def seed_page(child_id, text="처음 문장이에요.", book_status=None):
    db = TestingSessionLocal()
    try:
        project = Project(child_id=child_id)
        db.add(project); db.flush()
        story = Story(project_id=project.id, title="책", full_text="본문")
        db.add(story); db.flush()
        page = StoryPage(story_id=story.id, page_no=1, text=text,
                         scene_brief={"setting": "숲"})
        db.add(page); db.flush()
        if book_status:
            db.add(Book(project_id=project.id, child_id=child_id, title="책",
                        cover_s3_key="k", page_count=1, status=book_status))
        db.commit()
        return page.id
    finally:
        db.close()


class TestPageEdit:
    def test_parent_can_fix_a_sentence(self):
        email = "pe1@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic))
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "고친 문장이에요."}, headers=h(full))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["text"] == "고친 문장이에요."
        assert body["edited"] is True
        assert body["edited_at"]

    def test_illustration_is_marked_stale(self):
        """그림은 옛 문장을 그린 것이다 — 어긋났다는 사실이 남아야 한다."""
        email = "pe2@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic))
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "다른 문장"}, headers=h(full))
        assert r.json()["illustration_stale"] is True

    def test_previous_text_is_kept(self):
        """되돌릴 근거를 남긴다 — 고친 뒤 원문을 잃으면 복구할 수 없다."""
        email = "pe3@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic), text="원래 문장")
        client.patch(f"/api/v1/pages/{page_id}", json={"text": "새 문장"}, headers=h(full))
        db = TestingSessionLocal()
        try:
            page = db.query(StoryPage).filter_by(id=page_id).first()
            assert page.scene_brief["text_edit"]["previous"] == "원래 문장"
            assert page.scene_brief["setting"] == "숲", "기존 scene_brief 를 덮어썼다"
        finally:
            db.close()

    def test_same_text_is_not_recorded_as_edit(self):
        email = "pe4@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic), text="그대로")
        r = client.patch(f"/api/v1/pages/{page_id}", json={"text": "그대로"}, headers=h(full))
        assert r.status_code == 200
        assert r.json()["edited"] is False


class TestGuards:
    def test_published_book_is_locked(self):
        """이미 공유된 PDF 와 본문이 어긋나면 안 된다."""
        email = "pe5@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic), book_status="published")
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "바꿔보기"}, headers=h(full))
        assert r.status_code == 409

    def test_review_book_is_editable(self):
        email = "pe6@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic), book_status="review")
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "검토중에는 고칠 수 있다"}, headers=h(full))
        assert r.status_code == 200

    def test_other_users_page_is_not_found(self):
        """남의 책을 고치게 두면 안 된다."""
        owner = register_and_login("pe7a@test.com")
        page_id = seed_page(make_child(owner))
        other_basic = register_and_login("pe7b@test.com")
        other_full = full_token("pe7b@test.com", other_basic)
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "남의 책"}, headers=h(other_full))
        assert r.status_code == 404

    def test_child_mode_cannot_edit(self, monkeypatch):
        """부모 게이트가 켜져 있으면 PIN 없이는 못 고친다 — 아이 화면에서 본문이 바뀌면 안 된다.

        게이트가 꺼진 배포에서는 로그인 사용자를 부모로 간주하는 것이 기존 설계다
        (require_parent_mode). 그래서 게이트를 켠 조건에서 검사한다.
        """
        import app.api.deps as deps
        monkeypatch.setattr(deps, "parent_gate_enabled", lambda: True)
        email = "pe8@test.com"
        basic = register_and_login(email)
        page_id = seed_page(make_child(basic))
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "아이가 고침"}, headers=h(basic))
        assert r.status_code == 403

    def test_parent_pin_passes_the_gate(self, monkeypatch):
        import app.api.deps as deps
        monkeypatch.setattr(deps, "parent_gate_enabled", lambda: True)
        email = "pe8b@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic))
        r = client.patch(f"/api/v1/pages/{page_id}",
                         json={"text": "부모가 고침"}, headers=h(full))
        assert r.status_code == 200

    @pytest.mark.parametrize("text", ["", " ", "가" * 601])
    def test_invalid_text_is_rejected(self, text):
        email = "pe9@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        page_id = seed_page(make_child(basic))
        r = client.patch(f"/api/v1/pages/{page_id}", json={"text": text}, headers=h(full))
        assert r.status_code == 422

    def test_missing_page_is_404(self):
        email = "pe10@test.com"
        basic = register_and_login(email)
        full = full_token(email, basic)
        r = client.patch("/api/v1/pages/nope", json={"text": "없는 쪽"}, headers=h(full))
        assert r.status_code == 404
