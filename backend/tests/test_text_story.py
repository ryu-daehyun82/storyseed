"""텍스트 이야기 입력 API 테스트 — POST /api/v1/projects/{pid}/voice-notes/text"""

import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import get_db
from app.main import app
from app.models import Base
from app.models.creation import VoiceNote
from app.api.voice_notes import TEXT_REQUEST_HARD_MAX
from app.services.media import MAX_TEXT_CHARS

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_text_story.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

client = TestClient(app)


@pytest.fixture(autouse=True)
def use_db():
    """get_db를 테스트 DB로 오버라이드한다."""
    prev = app.dependency_overrides.get(get_db)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)


def h(token):
    return {"Authorization": f"Bearer {token}"}


def register_and_login(email):
    client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "password123",
        "display_name": "Parent",
        "consent_child_data": True,
    })
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return r.json()["access_token"]


def make_child(token, nickname="Kiddo"):
    r = client.post(
        "/api/v1/children",
        json={"nickname": nickname, "birth_year_month": "2019-05-01"},
        headers=h(token),
    )
    return r.json()["id"]


def make_project(token, child_id):
    r = client.post(
        f"/api/v1/children/{child_id}/projects/",
        json={"title_hint": "테스트"},
        headers=h(token),
    )
    return r.json()["id"]


def test_create_text_story_saves_transcript():
    token = register_and_login("text_story_1@test.com")
    child_id = make_child(token, "새싹이")
    project_id = make_project(token, child_id)

    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/text",
        json={"text": "용이 하늘을 날았어요", "by": "parent"},
        headers=h(token),
    )

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["transcript"] == "용이 하늘을 날았어요"
    assert body["duration_seconds"] == 0
    assert body["project_id"] == project_id

    db = TestingSessionLocal()
    try:
        note = db.query(VoiceNote).filter(VoiceNote.id == body["id"]).first()
        assert note is not None
        assert note.s3_key_original == ""
        assert note.transcript == "용이 하늘을 날았어요"
    finally:
        db.close()


def test_text_length_validation():
    token = register_and_login("text_story_2@test.com")
    child_id = make_child(token, "새싹이")
    project_id = make_project(token, child_id)

    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/text",
        json={"text": "", "by": "child"},
        headers=h(token),
    )
    assert r.status_code == 422, r.text

    # 직접 입력(JSON)도 파일 첨부와 똑같이 5만 자(MAX_TEXT_CHARS)까지 허용하고,
    # 초과분은 거절하지 않고 앞부분만 잘라 저장하며 truncated=true 로 알린다.
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/text",
        json={"text": "가" * (MAX_TEXT_CHARS + 1), "by": "child"},
        headers=h(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["truncated"] is True, r.text
    assert len(r.json()["transcript"]) == MAX_TEXT_CHARS

    # 다만 본문 크기 방어용 하드 상한(MAX_TEXT_CHARS*2)을 넘으면 422로 막는다
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/text",
        json={"text": "가" * (TEXT_REQUEST_HARD_MAX + 1), "by": "child"},
        headers=h(token),
    )
    assert r.status_code == 422, r.text

    # 상한 이내는 정상 저장되고 truncated=false 다
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/text",
        json={"text": "가" * 2001, "by": "child"},
        headers=h(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["truncated"] is False, r.text


def test_other_users_project_404():
    token_a = register_and_login("text_story_a@test.com")
    child_a = make_child(token_a, "A아이")
    project_a = make_project(token_a, child_a)

    token_b = register_and_login("text_story_b@test.com")

    r = client.post(
        f"/api/v1/projects/{project_a}/voice-notes/text",
        json={"text": "남의 프로젝트", "by": "parent"},
        headers=h(token_b),
    )
    assert r.status_code == 404
