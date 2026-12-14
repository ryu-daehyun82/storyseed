import os
import tempfile
from io import BytesIO
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from PIL import Image

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_storage.db")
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
from app.models.creation import Project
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


def make_png_bytes():
    """Create a 1x1 red PNG via Pillow."""
    img = Image.new("RGB", (1, 1), "red")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def setup_user_child_project(email):
    """Register user, login, create child, create project. Return (token, child_id, project_id)."""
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

    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "password123"},
    )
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


def upload_artwork(token, project_id, data, filename="art.png", content_type="image/png"):
    """Upload artwork file. Return response."""
    return client.post(
        f"/api/v1/projects/{project_id}/artworks",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": (filename, BytesIO(data), content_type)},
    )


def test_upload_artwork_success():
    """Upload PNG successfully → 201 with valid metadata."""
    token, child_id, project_id = setup_user_child_project("storage_upload_success@example.com")
    png_bytes = make_png_bytes()

    resp = upload_artwork(token, project_id, png_bytes)
    assert resp.status_code == 201

    body = resp.json()
    assert body["id"] is not None
    assert body["project_id"] == project_id
    assert body["child_id"] == child_id
    assert body["width"] == 1
    assert body["height"] == 1
    assert body["content_hash"] != ""
    assert body["original_url"] is not None


def test_upload_duplicate_returns_existing():
    """Upload same file twice to same project → second is 200 with same id."""
    token, child_id, project_id = setup_user_child_project("storage_upload_duplicate@example.com")
    png_bytes = make_png_bytes()

    resp1 = upload_artwork(token, project_id, png_bytes)
    assert resp1.status_code == 201
    artwork_id_1 = resp1.json()["id"]

    resp2 = upload_artwork(token, project_id, png_bytes)
    assert resp2.status_code == 200
    artwork_id_2 = resp2.json()["id"]
    assert artwork_id_1 == artwork_id_2

    from app.models.creation import Artwork
    session = TestingSessionLocal()
    try:
        count = session.query(Artwork).filter(Artwork.project_id == project_id).count()
        assert count == 1
    finally:
        session.close()


def test_same_image_in_other_project_creates_new_row():
    """Upload same image to different project → 201 with different id."""
    token, child_id, project_id_1 = setup_user_child_project("storage_upload_other_project@example.com")
    png_bytes = make_png_bytes()

    resp1 = upload_artwork(token, project_id_1, png_bytes)
    assert resp1.status_code == 201
    artwork_id_1 = resp1.json()["id"]

    session = TestingSessionLocal()
    try:
        project_2 = Project(child_id=child_id)
        session.add(project_2)
        session.commit()
        project_id_2 = project_2.id
    finally:
        session.close()

    resp2 = upload_artwork(token, project_id_2, png_bytes)
    assert resp2.status_code == 201
    artwork_id_2 = resp2.json()["id"]
    assert artwork_id_1 != artwork_id_2


def test_upload_other_users_project_404():
    """User B tries to upload to User A's project → 404."""
    token_a, child_id_a, project_id_a = setup_user_child_project("storage_user_a@example.com")

    resp_b_register = client.post(
        "/api/v1/auth/register",
        json={
            "email": "storage_user_b@example.com",
            "password": "password123",
            "display_name": "B",
            "consent_child_data": True,
        },
    )
    assert resp_b_register.status_code == 201

    resp_b_login = client.post(
        "/api/v1/auth/login",
        json={"email": "storage_user_b@example.com", "password": "password123"},
    )
    assert resp_b_login.status_code == 200
    token_b = resp_b_login.json()["access_token"]

    png_bytes = make_png_bytes()
    resp = upload_artwork(token_b, project_id_a, png_bytes)
    assert resp.status_code == 404


def test_fake_storage_immutable_unit():
    """FakeStorage.put_original raises ImmutableKeyError on duplicate key."""
    fake = FakeStorage()
    fake.put_original("originals/c/a.png", b"x", "image/png")

    with pytest.raises(ImmutableKeyError):
        fake.put_original("originals/c/a.png", b"x", "image/png")


def test_delete_derived_guard_unit():
    """FakeStorage and real Storage reject delete_derived on non-derived/ keys."""
    fake = FakeStorage()
    with pytest.raises(ImmutableKeyError):
        fake.delete_derived("originals/c/a.png")

    real = Storage.__new__(Storage)
    with pytest.raises(ImmutableKeyError):
        real.delete_derived("originals/x")


def test_strip_exif_unit():
    """strip_exif_and_normalize removes EXIF and converts to PNG."""
    img = Image.new("RGB", (10, 10), "blue")
    exif_obj = Image.Exif()
    exif_obj[0x0110] = "TestCam"

    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif_obj)
    jpeg_bytes = buf.getvalue()

    original_img = Image.open(BytesIO(jpeg_bytes))
    original_exif = dict(original_img.getexif())
    assert len(original_exif) > 0, "Precondition: JPEG should have EXIF data"

    out_bytes, w, h = strip_exif_and_normalize(jpeg_bytes)

    result_img = Image.open(BytesIO(out_bytes))
    assert result_img.format == "PNG"
    assert len(dict(result_img.getexif())) == 0
    assert (w, h) == (10, 10)
