import os, tempfile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_bible.db")
if os.path.exists(TEST_DB_PATH): os.remove(TEST_DB_PATH)
engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.models import Base, StoryBible, Character, Series, Book, Project
Base.metadata.create_all(bind=engine)

from app.main import app
from app.core.db import get_db

def override_get_db():
    db = TestingSessionLocal()
    try: yield db
    finally: db.close()

import pytest as _pytest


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

from app.services import bible_service

def register_user(email, password="password123", display_name="Parent A"):
    resp = client.post("/api/v1/auth/register", json={
        "email": email,
        "password": password,
        "display_name": display_name,
        "consent_child_data": True
    })
    return resp

def login(email, password="password123"):
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return resp.json()["access_token"]

def auth(token):
    return {"Authorization": f"Bearer {token}"}

def create_child(token, nickname="Kiddo"):
    resp = client.post(
        "/api/v1/children",
        json={"nickname": nickname, "birth_year_month": "2019-05-01"},
        headers=auth(token)
    )
    return resp.json()["id"]

def get_parent_full_token(token_basic):
    client.post("/api/v1/auth/pin", json={"pin": "1234"}, headers=auth(token_basic))
    resp = client.post("/api/v1/auth/pin/verify", json={"pin": "1234"}, headers=auth(token_basic))
    return resp.json()["access_token"]

def test_create_character_and_get_bible():
    register_user("bible_t1@example.com")
    token = login("bible_t1@example.com")
    child_id = create_child(token)

    resp = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {"species": "공룡", "color": "보라색"},
            "mutable": {"personality": "겁이 많음", "likes": "딸기"}
        },
        headers=auth(token)
    )
    assert resp.status_code == 201
    char_data = resp.json()
    assert char_data["name"] == "핑핑"
    assert char_data["kind"] == "공룡"
    assert char_data["immutable"]["species"] == "공룡"
    assert char_data["mutable"]["likes"] == "딸기"

    resp = client.get(
        f"/api/v1/children/{child_id}/bible/",
        headers=auth(token)
    )
    assert resp.status_code == 200
    bible_data = resp.json()
    assert bible_data["version"] == 1
    assert len(bible_data["characters"]) == 1
    assert bible_data["characters"][0]["name"] == "핑핑"
    assert bible_data["characters"][0]["immutable"]["species"] == "공룡"
    assert bible_data["characters"][0]["mutable"]["likes"] == "딸기"

def test_duplicate_character_name_409():
    register_user("bible_t2@example.com")
    token = login("bible_t2@example.com")
    child_id = create_child(token)

    resp1 = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {"species": "공룡"},
            "mutable": {"likes": "딸기"}
        },
        headers=auth(token)
    )
    assert resp1.status_code == 201

    resp2 = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "다른종류",
            "immutable": {},
            "mutable": {}
        },
        headers=auth(token)
    )
    assert resp2.status_code == 409

def test_patch_mutable_immutable_untouched():
    register_user("bible_t3@example.com")
    token = login("bible_t3@example.com")
    child_id = create_child(token)

    resp = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {"species": "공룡", "color": "보라색"},
            "mutable": {"personality": "겁이 많음", "likes": "딸기"}
        },
        headers=auth(token)
    )
    assert resp.status_code == 201
    char_id = resp.json()["id"]

    resp = client.patch(
        f"/api/v1/children/{child_id}/bible/characters/{char_id}",
        json={"mutable": {"likes": "블루베리"}},
        headers=auth(token)
    )
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["mutable"]["likes"] == "블루베리"
    assert updated["mutable"]["personality"] == "겁이 많음"
    assert updated["immutable"]["species"] == "공룡"
    assert updated["immutable"]["color"] == "보라색"

def test_other_users_child_bible_404():
    register_user("bible_t4a@example.com")
    token_a = login("bible_t4a@example.com")
    child_id_a = create_child(token_a)

    register_user("bible_t4b@example.com")
    token_b = login("bible_t4b@example.com")

    resp = client.get(
        f"/api/v1/children/{child_id_a}/bible/",
        headers=auth(token_b)
    )
    assert resp.status_code == 404

    resp = client.post(
        f"/api/v1/children/{child_id_a}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {},
            "mutable": {}
        },
        headers=auth(token_b)
    )
    assert resp.status_code == 404

def test_retire_requires_parent_full(monkeypatch):
    from app.core.config import get_settings
    # 게이트 ON 사양(PIN 필수) 검증 — 기본값은 게이트 OFF
    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)
    register_user("bible_t5@example.com")
    token_basic = login("bible_t5@example.com")
    child_id = create_child(token_basic)

    resp = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {"species": "공룡"},
            "mutable": {"likes": "딸기"}
        },
        headers=auth(token_basic)
    )
    assert resp.status_code == 201
    char_id = resp.json()["id"]

    resp = client.delete(
        f"/api/v1/children/{child_id}/bible/characters/{char_id}",
        headers=auth(token_basic)
    )
    assert resp.status_code == 403

    token_full = get_parent_full_token(token_basic)

    resp = client.delete(
        f"/api/v1/children/{child_id}/bible/characters/{char_id}",
        headers=auth(token_full)
    )
    assert resp.status_code == 204

    resp = client.get(
        f"/api/v1/children/{child_id}/bible/",
        headers=auth(token_full)
    )
    assert resp.status_code == 200
    bible_data = resp.json()
    assert len(bible_data["characters"]) == 0

def test_snapshot_and_inherit_for_new_book():
    register_user("bible_t6@example.com")
    token = login("bible_t6@example.com")
    child_id = create_child(token)

    db = TestingSessionLocal()
    try:
        bible = bible_service.get_or_create_bible(db, child_id)
        char = bible_service.create_character(
            db, bible,
            name="핑핑",
            kind="공룡",
            immutable={"species": "공룡", "color": "보라색"},
            mutable={"personality": "겁이 많음", "likes": "딸기"}
        )
        snap = bible_service.snapshot_bible(db, bible)
        assert snap.version == 1
        assert bible.version == 2
        assert snap.snapshot["characters"][0]["mutable"]["likes"] == "딸기"

        series = Series(child_id=child_id, title="시리즈")
        db.add(series)
        db.commit()
        db.refresh(series)

        project1 = Project(child_id=child_id, series_id=series.id, status="draft")
        db.add(project1)
        db.commit()
        db.refresh(project1)

        book1 = Book(
            project_id=project1.id,
            child_id=child_id,
            series_id=series.id,
            series_no=1,
            title="1권",
            cover_s3_key="covers/x.png",
            page_count=12,
            status="review",
            bible_snapshot_version=snap.version
        )
        db.add(book1)
        db.commit()

        bible_service.update_character_mutable(db, char, {"likes": "수박"})

        project2 = Project(child_id=child_id, series_id=series.id, status="draft")
        db.add(project2)
        db.commit()
        db.refresh(project2)

        ctx = bible_service.inherit_for_new_book(db, project2)
        assert ctx["characters"][0]["mutable"]["likes"] == "딸기"

        live = bible_service.load_bible_context(db, child_id)
        assert live["characters"][0]["mutable"]["likes"] == "수박"
    finally:
        db.close()

def test_bible_response_includes_ref_image_urls():
    register_user("bible_t7@example.com")
    token = login("bible_t7@example.com")
    child_id = create_child(token)

    resp = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {"species": "공룡"},
            "mutable": {"likes": "딸기"}
        },
        headers=auth(token)
    )
    assert resp.status_code == 201
    assert resp.json()["ref_image_urls"] == []

    resp = client.get(
        f"/api/v1/children/{child_id}/bible/",
        headers=auth(token)
    )
    assert resp.status_code == 200
    assert resp.json()["characters"][0]["ref_image_urls"] == []

def test_update_character_mutable_still_rejects_immutable_keys():
    register_user("bible_t8@example.com")
    token = login("bible_t8@example.com")
    child_id = create_child(token)

    resp = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={
            "name": "핑핑",
            "kind": "공룡",
            "immutable": {"species": "공룡", "color": "보라색"},
            "mutable": {"likes": "딸기"}
        },
        headers=auth(token)
    )
    assert resp.status_code == 201
    char_id = resp.json()["id"]

    resp = client.patch(
        f"/api/v1/children/{child_id}/bible/characters/{char_id}",
        json={"mutable": {"color": "청록색"}},
        headers=auth(token)
    )
    assert resp.status_code == 400

    resp = client.patch(
        f"/api/v1/children/{child_id}/bible/characters/{char_id}",
        json={"mutable": {"likes": "포도"}},
        headers=auth(token)
    )
    assert resp.status_code == 200
    assert resp.json()["mutable"]["likes"] == "포도"
    assert resp.json()["immutable"]["color"] == "보라색"

def test_update_character_canon_partial_merge_service_level():
    register_user("bible_t9@example.com")
    token = login("bible_t9@example.com")
    child_id = create_child(token)

    db = TestingSessionLocal()
    try:
        bible = bible_service.get_or_create_bible(db, child_id)
        char = bible_service.create_character(
            db, bible,
            name="핑핑",
            kind="공룡",
            immutable={"species": "공룡", "color": "보라색"},
            mutable={"likes": "딸기", "personality": "겁이 많음"}
        )

        bible_service.update_character_canon(
            db, char,
            immutable_patch={"color": "청록색"},
            mutable_patch={},
            name=None,
            kind=None
        )
        assert char.canonical_desc["immutable"] == {"species": "공룡", "color": "청록색"}
        assert char.canonical_desc["mutable"] == {"likes": "딸기", "personality": "겁이 많음"}

        bible_service.update_character_canon(
            db, char,
            name="핑핑이",
            kind="아기공룡"
        )
        assert char.name == "핑핑이"
        assert char.kind == "아기공룡"
    finally:
        db.close()
