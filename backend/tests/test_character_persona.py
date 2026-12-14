import os, tempfile
from io import BytesIO
from urllib.parse import urlsplit

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from PIL import Image

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_character_persona.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)
engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.models import Base, StoryBible, StoryBibleSnapshot, Character
Base.metadata.create_all(bind=engine)

from app.main import app
from app.core.db import get_db
from app.services import bible_service
import app.api.bible as bible_module


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _use_module_db():
    prev = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev is not None:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)


class FakeStorage:
    """dict-based stand-in for Storage."""
    def __init__(self):
        self.objects = {}

    def put_derived(self, key, data, content_type):
        self.objects[key] = data
        return key

    def presigned_get_url(self, key, expires_seconds=600):
        return f"http://fake/{key}?sig=x"

    def get_bytes(self, key):
        return self.objects[key]


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(bible_module, "get_storage", lambda: fake)
    return fake


client = TestClient(app)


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
    resp = client.post("/api/v1/children", json={"nickname": nickname, "birth_year_month": "2019-05-01"}, headers=auth(token))
    return resp.json()["id"]


def get_parent_full_token(token_basic):
    resp = client.post("/api/v1/auth/pin", json={"pin": "1234"}, headers=auth(token_basic))
    resp = client.post("/api/v1/auth/pin/verify", json={"pin": "1234"}, headers=auth(token_basic))
    return resp.json()["access_token"]


def make_png(color=(120, 60, 200), size=(48, 48)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def create_character_via_api(token, child_id, name="핑핑", kind="공룡", immutable=None, mutable=None):
    if immutable is None:
        immutable = {"species": "공룡", "color": "보라색"}
    if mutable is None:
        mutable = {"personality": "겁이 많음"}
    resp = client.post(
        f"/api/v1/children/{child_id}/bible/characters",
        json={"name": name, "kind": kind, "immutable": immutable, "mutable": mutable},
        headers=auth(token)
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def test_canon_edit_immutable_creates_snapshot_and_bumps_version():
    register_user("persona_t1@example.com")
    token = login("persona_t1@example.com")
    child_id = create_child(token)
    character_id = create_character_via_api(token, child_id)

    resp = client.get(f"/api/v1/children/{child_id}/bible/", headers=auth(token))
    version_before = resp.json()["version"]

    parent_full_token = get_parent_full_token(token)
    resp = client.put(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/canon",
        json={"immutable": {"color": "청록색"}, "mutable": {"likes": "수박"}},
        headers=auth(parent_full_token)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["immutable"]["color"] == "청록색"
    assert body["mutable"]["likes"] == "수박"
    assert body["immutable"]["species"] == "공룡"
    assert body["snapshot_version"] is not None
    assert body["snapshot_version"] == version_before

    resp = client.get(f"/api/v1/children/{child_id}/bible/", headers=auth(token))
    assert resp.json()["version"] == version_before + 1

    db = TestingSessionLocal()
    try:
        bible = db.query(StoryBible).filter(StoryBible.child_id == child_id).first()
        assert bible is not None
        snapshot = db.query(StoryBibleSnapshot).filter(StoryBibleSnapshot.story_bible_id == bible.id, StoryBibleSnapshot.version == version_before).first()
        assert snapshot is not None
    finally:
        db.close()


def test_canon_edit_requires_parent_mode(monkeypatch):
    from app.core.config import get_settings
    # 게이트 ON 사양(PIN 필수) 검증 — 기본값은 게이트 OFF
    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)
    register_user("persona_t2@example.com")
    token = login("persona_t2@example.com")
    child_id = create_child(token)
    character_id = create_character_via_api(token, child_id)

    resp = client.put(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/canon",
        json={"immutable": {"color": "청록색"}},
        headers=auth(token)
    )
    assert resp.status_code == 403


def test_upload_two_ref_images_then_limit():
    register_user("persona_t3@example.com")
    token = login("persona_t3@example.com")
    child_id = create_child(token)
    character_id = create_character_via_api(token, child_id)

    resp1 = client.post(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/images",
        files={"file": ("a.png", make_png(), "image/png")},
        headers=auth(token)
    )
    assert resp1.status_code == 201

    resp2 = client.post(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/images",
        files={"file": ("b.png", make_png(color=(10, 20, 30)), "image/png")},
        headers=auth(token)
    )
    assert resp2.status_code == 201
    assert resp2.json()["ref_image_count"] == 2
    assert len(resp2.json()["ref_image_urls"]) == 2

    resp = client.get(f"/api/v1/children/{child_id}/bible/", headers=auth(token))
    chars = resp.json()["characters"]
    target = [c for c in chars if c["id"] == character_id][0]
    assert len(target["ref_image_urls"]) == 2

    for i in range(3):
        resp = client.post(
            f"/api/v1/children/{child_id}/bible/characters/{character_id}/images",
            files={"file": (f"c{i}.png", make_png(color=(i, 100, 200)), "image/png")},
            headers=auth(token)
        )
        assert resp.status_code == 201

    resp6 = client.post(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/images",
        files={"file": ("six.png", make_png(color=(1, 2, 3)), "image/png")},
        headers=auth(token)
    )
    assert resp6.status_code == 400


def _path_only(url: str) -> str:
    """서명 URL에서 쿼리스트링(?t=<JWT>)을 제외한 경로만 반환."""
    return urlsplit(url).path


def _paths_only(urls: list) -> list:
    return [_path_only(u) for u in urls]


def test_delete_ref_image_by_index():
    register_user("persona_t4@example.com")
    token = login("persona_t4@example.com")
    child_id = create_child(token)
    character_id = create_character_via_api(token, child_id)

    urls = []
    for i in range(3):
        resp = client.post(
            f"/api/v1/children/{child_id}/bible/characters/{character_id}/images",
            files={"file": (f"img{i}.png", make_png(color=(i * 10, 50, 100)), "image/png")},
            headers=auth(token)
        )
        assert resp.status_code == 201
        urls = resp.json()["ref_image_urls"]

    assert len(urls) == 3
    paths_before = _paths_only(urls)

    parent_full_token = get_parent_full_token(token)
    resp = client.delete(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/images/1",
        headers=auth(parent_full_token)
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ref_image_count"] == 2
    remaining_paths = _paths_only(body["ref_image_urls"])
    assert paths_before[1] not in remaining_paths
    assert paths_before[0] in remaining_paths
    assert paths_before[2] in remaining_paths

    resp = client.delete(
        f"/api/v1/children/{child_id}/bible/characters/{character_id}/images/99",
        headers=auth(parent_full_token)
    )
    assert resp.status_code == 404


def test_list_reusable_characters_active_only():
    register_user("persona_t5@example.com")
    token = login("persona_t5@example.com")
    child_id = create_child(token)
    char1_id = create_character_via_api(token, child_id, name="핑핑")
    char2_id = create_character_via_api(token, child_id, name="토토")

    parent_full_token = get_parent_full_token(token)
    resp = client.delete(
        f"/api/v1/children/{child_id}/bible/characters/{char2_id}",
        headers=auth(parent_full_token)
    )
    assert resp.status_code == 204

    resp = client.get(f"/api/v1/children/{child_id}/characters", headers=auth(token))
    assert resp.status_code == 200
    chars = resp.json()["characters"]
    assert len(chars) == 1
    assert chars[0]["name"] == "핑핑"
    assert "used_in_books" in chars[0]
    assert isinstance(chars[0]["used_in_books"], int)
    assert isinstance(chars[0]["ref_image_urls"], list)
    assert "last_used_at" in chars[0]

    register_user("persona_t5_other@example.com")
    token2 = login("persona_t5_other@example.com")
    create_child(token2, nickname="OtherKid")
    resp = client.get(f"/api/v1/children/{child_id}/characters", headers=auth(token2))
    assert resp.status_code == 404


def test_register_new_characters_is_idempotent():
    register_user("persona_t6@example.com")
    token = login("persona_t6@example.com")
    child_id = create_child(token)

    db = TestingSessionLocal()
    try:
        bible = bible_service.get_or_create_bible(db, child_id)
        candidates = [{"name": "구름이", "kind": "토끼", "immutable": {"color": "흰색"}, "mutable": {"likes": "당근"}}]

        new_chars = bible_service.register_new_characters(db, bible, candidates)
        assert len(new_chars) == 1

        new_chars2 = bible_service.register_new_characters(db, bible, candidates)
        assert len(new_chars2) == 0

        active_chars = db.query(Character).filter(
            Character.story_bible_id == bible.id,
            Character.name == "구름이",
            Character.status == "active"
        ).all()
        assert len(active_chars) == 1

        blank_candidates = [{"name": "  "}]
        skipped = bible_service.register_new_characters(db, bible, blank_candidates)
        assert len(skipped) == 0
    finally:
        db.close()


def test_find_character_by_name_normalizes():
    register_user("persona_t7@example.com")
    token = login("persona_t7@example.com")
    child_id = create_child(token)

    db = TestingSessionLocal()
    try:
        bible = bible_service.get_or_create_bible(db, child_id)
        bible_service.create_character(db, bible, name="핑 핑", kind="공룡", immutable={}, mutable={})
        bible_service.create_character(db, bible, name="Bora", kind="토끼", immutable={}, mutable={})

        assert bible_service.find_character_by_name(db, bible, "핑핑") is not None
        assert bible_service.find_character_by_name(db, bible, " 핑 핑 ") is not None
        assert bible_service.find_character_by_name(db, bible, "bora") is not None
        assert bible_service.find_character_by_name(db, bible, "BORA") is not None
        assert bible_service.find_character_by_name(db, bible, "없음") is None
        assert bible_service.find_character_by_name(db, bible, "") is None
    finally:
        db.close()
