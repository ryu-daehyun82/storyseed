import os, tempfile
import json
from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
import pytest as _pytest

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_outline.db")
if os.path.exists(TEST_DB_PATH): os.remove(TEST_DB_PATH)
engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.models import Base, User, Child
Base.metadata.create_all(bind=engine)

from app.main import app
from app.core.db import get_db
from app.models.creation import Project, Artwork, VoiceNote
from app.models.ops import GenerationJob
from app.engines.llm_router import LLMRouter, MockAdapter
import app.api.outline as outline_api


def override_get_db():
    db = TestingSessionLocal()
    try: yield db
    finally: db.close()


@_pytest.fixture(autouse=True)
def _use_module_db():
    prev = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev is not None:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)


client = TestClient(app)


def register_user(email, password="password123", display_name="Parent A"):
    return client.post("/api/v1/auth/register", json={"email": email, "password": password, "display_name": display_name, "consent_child_data": True})


def login(email, password="password123"):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}).json()["access_token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def setup_project(email, *, birth=date(2019, 1, 1), with_artwork=True, with_voice=True):
    """returns (token, job_id, project_id)"""
    register_user(email)
    token = login(email)
    db = TestingSessionLocal()
    try:
        user = db.query(User).filter(User.email == email).first()
        child = Child(user_id=user.id, nickname="새싹이", birth_year_month=birth)
        db.add(child)
        db.commit()
        db.refresh(child)
        project = Project(child_id=child.id, status="draft")
        db.add(project)
        db.commit()
        db.refresh(project)
        if with_artwork:
            artwork = Artwork(
                project_id=project.id,
                child_id=child.id,
                s3_key_original="raw/a.png",
                content_hash="h1",
                understanding={
                    "objects": [{"label": "고양이", "confidence": 0.9}, {"label": "나무", "confidence": 0.7}],
                    "colors": ["노랑"],
                    "mood": "즐거움",
                    "scene_guess": "고양이가 나무 아래에서 논다",
                    "style_fingerprint": {},
                    "safety_flags": [],
                },
            )
            db.add(artwork)
        if with_voice:
            voice = VoiceNote(
                project_id=project.id,
                child_id=child.id,
                s3_key_original="raw/a.m4a",
                duration_seconds=5,
                transcript="고양이랑 놀았어요",
            )
            db.add(voice)
        job = GenerationJob(project_id=project.id, kind="full", status="QUEUED")
        db.add(job)
        db.commit()
        db.refresh(job)
        return token, job.id, project.id
    finally:
        db.close()


_OPTIONS = [
    {"id": "a", "label": "같이 놀자고 해볼까?", "emoji": "🤝"},
    {"id": "b", "label": "혼자 가볼까?", "emoji": "🚶"},
    {"id": "c", "label": "숨어서 볼까?", "emoji": "👀"},
]

CANNED = json.dumps({
    "chapters": [
        {"index": 0, "title": "만남", "summary": "새싹이가 고양이를 만난다.", "beat": "기", "options": _OPTIONS},
        {"index": 1, "title": "모험", "summary": "고양이와 함께 모험을 떠난다.", "beat": "승", "options": _OPTIONS},
        {"index": 2, "title": "위기", "summary": "큰 비가 내린다.", "beat": "전", "options": _OPTIONS},
        {"index": 3, "title": "집으로", "summary": "무사히 집에 돌아온다.", "beat": "결", "options": _OPTIONS},
    ]
})


def make_router(canned: str):
    adapter = MockAdapter(canned)
    return LLMRouter(adapters={"openai": adapter}, default="openai"), adapter


def test_outline_generated_on_first_get(monkeypatch):
    token, job_id, _ = setup_project("outline_t1@example.com")
    router_obj, adapter = make_router(CANNED)
    monkeypatch.setattr(outline_api, "get_router", lambda: router_obj)
    resp = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "awaiting_input"
    chapters = data["chapters"]
    assert len(chapters) == 4
    assert [c["beat"] for c in chapters] == ["기", "승", "전", "결"]
    for i, ch in enumerate(chapters):
        assert ch["index"] == i
        assert 2 <= len(ch["options"]) <= 3
        for opt in ch["options"]:
            assert "id" in opt
            assert "label" in opt
            assert "emoji" in opt
    assert len(adapter.calls) == 1


def test_second_get_uses_stored_outline(monkeypatch):
    token, job_id, _ = setup_project("outline_t2@example.com")
    router_obj, adapter = make_router(CANNED)
    monkeypatch.setattr(outline_api, "get_router", lambda: router_obj)
    first = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    second = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    assert first.status_code == 200
    assert second.status_code == 200
    assert len(adapter.calls) == 1
    assert first.json() == second.json()


def test_other_users_job_404():
    _token_a, job_id, _ = setup_project("outline_t3a@example.com")
    register_user("outline_t3b@example.com")
    token_b = login("outline_t3b@example.com")
    resp_get = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token_b))
    assert resp_get.status_code == 404
    resp_post = client.post(f"/api/v1/jobs/{job_id}/outline/confirm", json={"interventions": []}, headers=auth(token_b))
    assert resp_post.status_code == 404


def test_no_input_returns_422():
    token, job_id, _ = setup_project("outline_t4@example.com", with_artwork=False, with_voice=False)
    resp = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    assert resp.status_code == 422
    assert resp.json()["detail"] == "그림이나 이야기가 필요해요"


def test_confirm_saves_interventions_and_status(monkeypatch):
    token, job_id, project_id = setup_project("outline_t5@example.com")
    router_obj, _adapter = make_router(CANNED)
    monkeypatch.setattr(outline_api, "get_router", lambda: router_obj)
    client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    resp = client.post(
        f"/api/v1/jobs/{job_id}/outline/confirm",
        json={"interventions": [
            {"chapter_index": 0, "choice_id": "a", "text": None, "by": "child"},
            {"chapter_index": 2, "choice_id": None, "text": "용이 나왔으면 좋겠어", "by": "parent"},
        ]},
        headers=auth(token),
    )
    assert resp.status_code == 202
    db = TestingSessionLocal()
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        assert project.options["outline_status"] == "confirmed"
        assert project.options["outline_interventions"][0]["choice_label"] == "같이 놀자고 해볼까?"
        assert project.options["outline_interventions"][1]["choice_label"] is None
        assert project.options["outline_interventions"][1]["text"] == "용이 나왔으면 좋겠어"
        assert project.options["outline_interventions"][1]["by"] == "parent"
    finally:
        db.close()
    resp_get = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    assert resp_get.status_code == 200
    assert resp_get.json()["status"] == "confirmed"


def test_confirm_empty_interventions_ok(monkeypatch):
    token, job_id, project_id = setup_project("outline_t6@example.com")
    router_obj, _adapter = make_router(CANNED)
    monkeypatch.setattr(outline_api, "get_router", lambda: router_obj)
    client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    resp = client.post(f"/api/v1/jobs/{job_id}/outline/confirm", json={"interventions": []}, headers=auth(token))
    assert resp.status_code == 202
    db = TestingSessionLocal()
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        assert project.options["outline_interventions"] == []
    finally:
        db.close()


def test_age_five_gets_two_options(monkeypatch):
    token, job_id, _ = setup_project("outline_t7@example.com", birth=date(2021, 1, 1))
    router_obj, adapter = make_router(CANNED)
    monkeypatch.setattr(outline_api, "get_router", lambda: router_obj)
    resp = client.get(f"/api/v1/jobs/{job_id}/outline", headers=auth(token))
    assert resp.status_code == 200
    chapters = resp.json()["chapters"]
    for ch in chapters:
        assert len(ch["options"]) == 2
    assert "정확히 2개 붙입니다" in adapter.calls[0]["system"]
    assert adapter.calls[0]["json_mode"] is True
