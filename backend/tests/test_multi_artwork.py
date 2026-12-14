import os
import tempfile
from io import BytesIO
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from PIL import Image

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_multi_artwork.db")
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

from app.core.storage import ImmutableKeyError, Storage
from app.services.media import strip_exif_and_normalize
from app.models.creation import Project, Artwork
import app.api.artworks as artworks_module
import app.api.voice_notes as voice_notes_module


class FakeStorage:
    """dict-based stand-in for Storage."""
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
    monkeypatch.setattr(voice_notes_module, "get_storage", lambda: fake)
    return fake


def make_png_bytes_color(color):
    """Create a 1x1 PNG of the given color (distinct content_hash per color)."""
    img = Image.new("RGB", (1, 1), color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_png_bytes():
    return make_png_bytes_color("red")


def setup_user_child_project(email):
    """Register user, login, create child, create project. Return (token, child_id, project_id)."""
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": "P", "consent_child_data": True},
    )
    assert resp.status_code == 201

    login_resp = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]

    child_resp = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token}"},
        json={"nickname": "Child", "birth_year_month": "2019-05-01"},
    )
    assert child_resp.status_code == 201
    child_id = child_resp.json()["id"]

    db = TestingSessionLocal()
    try:
        project = Project(child_id=child_id)
        db.add(project)
        db.commit()
        project_id = project.id
    finally:
        db.close()

    return token, child_id, project_id


def upload_single(token, project_id, data, filename="art.png"):
    """Legacy single-file field upload."""
    return client.post(
        f"/api/v1/projects/{project_id}/artworks",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": (filename, BytesIO(data), "image/png")},
    )


def upload_many(token, project_id, datas):
    """Multi-file `files` field upload."""
    return client.post(
        f"/api/v1/projects/{project_id}/artworks",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", (f"art{i}.png", BytesIO(d), "image/png")) for i, d in enumerate(datas)],
    )


def create_extra_project(child_id):
    db = TestingSessionLocal()
    try:
        project = Project(child_id=child_id)
        db.add(project)
        db.commit()
        return project.id
    finally:
        db.close()


def count_artworks(project_id):
    db = TestingSessionLocal()
    try:
        return db.query(Artwork).filter(
            Artwork.project_id == project_id,
            Artwork.deleted_at.is_(None),
        ).count()
    finally:
        db.close()


def test_same_project_reupload_is_idempotent():
    """Same image re-uploaded to the same project → 200 with the same id, no new row."""
    token, child_id, project_id = setup_user_child_project("multi_idem@example.com")
    png = make_png_bytes()

    resp1 = upload_single(token, project_id, png)
    assert resp1.status_code == 201
    id1 = resp1.json()["id"]

    resp2 = upload_single(token, project_id, png)
    assert resp2.status_code == 200
    assert resp2.json()["id"] == id1
    assert count_artworks(project_id) == 1


def test_same_image_different_project_creates_new_row():
    """Same image in a different project of the same child → 201 (unique scope is now project)."""
    token, child_id, project_id1 = setup_user_child_project("multi_diffproj@example.com")
    project_id2 = create_extra_project(child_id)
    png = make_png_bytes()

    resp1 = upload_single(token, project_id1, png)
    resp2 = upload_single(token, project_id2, png)

    assert resp1.status_code == 201
    assert resp2.status_code == 201
    assert resp1.json()["id"] != resp2.json()["id"]
    assert count_artworks(project_id1) == 1
    assert count_artworks(project_id2) == 1


def test_multi_upload_three_files():
    """Three images in one request → list of 3 with order 0/1/2, matching GET list order."""
    token, child_id, project_id = setup_user_child_project("multi_three@example.com")
    datas = [
        make_png_bytes_color("red"),
        make_png_bytes_color("green"),
        make_png_bytes_color("blue"),
    ]

    resp = upload_many(token, project_id, datas)
    assert resp.status_code == 201
    body = resp.json()
    assert isinstance(body, list)
    assert len(body) == 3
    assert [r["order"] for r in body] == [0, 1, 2]
    ids = [r["id"] for r in body]

    get_resp = client.get(
        f"/api/v1/projects/{project_id}/artworks",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert get_resp.status_code == 200
    items = get_resp.json()
    assert len(items) == 3
    assert [r["order"] for r in items] == [0, 1, 2]
    assert [r["id"] for r in items] == ids


def test_over_limit_rejected():
    """Seven images at once → 400 over-limit."""
    token, child_id, project_id = setup_user_child_project("multi_over@example.com")
    datas = [
        make_png_bytes_color(c)
        for c in ("red", "green", "blue", "yellow", "purple", "orange", "black")
    ]

    resp = upload_many(token, project_id, datas)
    assert resp.status_code == 400
    assert "6장" in resp.json()["detail"]


def test_single_file_field_backward_compatible():
    """Legacy single `file` field still returns a single object (not a list)."""
    token, child_id, project_id = setup_user_child_project("multi_single@example.com")
    png = make_png_bytes()

    resp = upload_single(token, project_id, png)
    assert resp.status_code == 201
    body = resp.json()
    assert isinstance(body, dict)
    for key in ("id", "project_id", "child_id", "content_hash"):
        assert key in body
