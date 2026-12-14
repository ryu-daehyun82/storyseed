import tempfile
import os
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

from app.models import Base, Child, Project, VoiceNote, Artwork, Book, SafetyLog
from app.main import app
from app.core.db import get_db
from app.core.storage import ImmutableKeyError, Storage
from app.services.privacy import mask_child_refs, unmask, assert_no_pii, PIILeakError, purge_expired_voice_originals, delete_child_cascade
import app.api.privacy as privacy_api_module

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_privacy.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

client = TestClient(app)


class FakeStorage:
    """Fake S3 storage for testing."""
    def __init__(self):
        self.objects = {}

    def put_original(self, key, data):
        if key in self.objects:
            raise ImmutableKeyError(f"Key {key} already exists")
        self.objects[key] = data

    def put_derived(self, key, data):
        self.objects[key] = data

    def presigned_get_url(self, key, expiration=3600):
        return f"https://fake.s3.com/{key}"

    def delete_derived(self, key):
        if not key.startswith("derived/"):
            raise ImmutableKeyError(f"Can only delete derived/ keys")
        self.objects.pop(key, None)

    def ensure_bucket(self):
        pass

    def purge_original(self, key):
        if not key.startswith(("originals/", "voice/")):
            raise ImmutableKeyError(f"Can only purge originals/ or voice/ keys")
        self.objects.pop(key, None)


@pytest.fixture(autouse=True)
def use_db():
    """Override get_db for tests."""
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


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    """Provide fake storage."""
    fake = FakeStorage()
    monkeypatch.setattr(privacy_api_module, "get_storage", lambda: fake)
    return fake


def h(token):
    """Auth header helper."""
    return {"Authorization": f"Bearer {token}"}


def register_and_login(email):
    """Register and login, return basic token."""
    client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "password123",
        "display_name": "Parent",
        "consent_child_data": True
    })
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return r.json()["access_token"]


def full_token(email, basic):
    """Get full token after PIN verification."""
    client.post("/api/v1/auth/pin", json={"pin": "1234"}, headers=h(basic))
    r = client.post("/api/v1/auth/pin/verify", json={"pin": "1234"}, headers=h(basic))
    return r.json()["access_token"]


def make_child(token, nickname="Kiddo"):
    """Create child via API."""
    r = client.post("/api/v1/children", json={
        "nickname": nickname,
        "birth_year_month": "2019-05-01"
    }, headers=h(token))
    return r.json()["id"]


def add_voice_note(db, fake, child_id, key, created_at=None):
    """Add voice note to DB and fake storage."""
    project = db.query(Project).filter_by(child_id=child_id).first()
    if not project:
        project = Project(child_id=child_id)
        db.add(project)
        db.flush()
    fake.objects[key] = b"audio"
    kwargs = {"project_id": project.id, "child_id": child_id, "s3_key_original": key, "duration_seconds": 5}
    if created_at is not None:
        kwargs["created_at"] = created_at
    note = VoiceNote(**kwargs)
    db.add(note)
    db.commit()
    return note.id


def test_mask_unmask_roundtrip():
    """Test masking and unmasking with nickname."""
    text = "철수는 그림을 그렸다. 철수 최고!"
    masked, mapping = mask_child_refs(text, "철수")
    assert "철수" not in masked
    assert mapping == {"아이": "철수"}
    assert unmask(masked, mapping) == text

    masked_empty, mapping_empty = mask_child_refs(text, "")
    assert masked_empty == text
    assert mapping_empty == {}


def test_assert_no_pii():
    """Test PII detection."""
    with pytest.raises(PIILeakError):
        assert_no_pii("철수 앞에", ["철수"])

    with pytest.raises(PIILeakError):
        assert_no_pii("John did it", ["john"])

    assert_no_pii("clean text", ["철수"])
    assert_no_pii("anything", [])


def test_purge_batch(fake_storage):
    """Test voice note purge with retention policy."""
    basic = register_and_login("ptest1@test.com")
    full = full_token("ptest1@test.com", basic)
    child_id = make_child(full)

    now = datetime.now(timezone.utc)
    old_key = "voice/c1/old.webm"
    recent_key = "voice/c1/recent.webm"

    db = TestingSessionLocal()
    add_voice_note(db, fake_storage, child_id, old_key, created_at=now - timedelta(days=91))
    add_voice_note(db, fake_storage, child_id, recent_key, created_at=now - timedelta(days=89))
    db.close()

    db = TestingSessionLocal()
    result = purge_expired_voice_originals(db, fake_storage, dry_run=True)
    assert result == 1
    assert old_key in fake_storage.objects
    assert recent_key in fake_storage.objects
    old_note = db.query(VoiceNote).filter_by(s3_key_original=old_key).first()
    assert old_note.original_purged_at is None
    db.close()

    db = TestingSessionLocal()
    result = purge_expired_voice_originals(db, fake_storage, dry_run=False)
    assert result == 1
    assert old_key not in fake_storage.objects
    assert recent_key in fake_storage.objects

    old_note = db.query(VoiceNote).filter_by(s3_key_original=old_key).first()
    assert old_note.original_purged_at is not None
    recent_note = db.query(VoiceNote).filter_by(s3_key_original=recent_key).first()
    assert recent_note.original_purged_at is None

    log = db.query(SafetyLog).filter_by(stage="input_voice", rule="retention_purge").first()
    assert log is not None
    assert log.action == "purged"
    assert log.severity == "info"
    db.close()


def test_purge_original_guard(fake_storage):
    """Test that purge_original guards against non-original keys."""
    with pytest.raises(ImmutableKeyError):
        fake_storage.purge_original("derived/x")

    s = Storage.__new__(Storage)
    with pytest.raises(ImmutableKeyError):
        s.purge_original("derived/x")


def test_delete_child_cascade(fake_storage):
    """Test cascade delete of child and all assets."""
    basic = register_and_login("ptest2@test.com")
    full = full_token("ptest2@test.com", basic)
    child_id = make_child(full)

    db = TestingSessionLocal()
    child = db.query(Child).filter_by(id=child_id).first()

    p1 = Project(child_id=child_id)
    db.add(p1)
    db.flush()

    voice_key = "voice/c2/a.webm"
    fake_storage.objects[voice_key] = b"audio"
    note = VoiceNote(project_id=p1.id, child_id=child_id, s3_key_original=voice_key, duration_seconds=5)
    db.add(note)

    art_key = "originals/c2/art.png"
    fake_storage.objects[art_key] = b"image"
    artwork = Artwork(project_id=p1.id, child_id=child_id, s3_key_original=art_key, content_hash="h" * 8)
    db.add(artwork)

    p2 = Project(child_id=child_id)
    db.add(p2)
    db.flush()

    cover_key = "derived/c2/cover.png"
    fake_storage.objects[cover_key] = b"cover"
    book = Book(project_id=p2.id, child_id=child_id, title="T", cover_s3_key=cover_key, page_count=12)
    db.add(book)
    db.commit()

    result = delete_child_cascade(db, fake_storage, child)
    assert result == {"voice_purged": 1, "artworks": 1, "books": 1, "language_snapshots": 0}

    db.refresh(child)
    assert child.deleted_at is not None
    assert voice_key not in fake_storage.objects

    db.refresh(artwork)
    assert artwork.deleted_at is not None
    db.refresh(book)
    assert book.deleted_at is not None
    db.close()


def test_privacy_api_requires_parent_full(monkeypatch):
    """Test that delete child requires full token, not basic. (게이트 ON 상태)"""
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)
    basic = register_and_login("ptest3@test.com")
    child_id = make_child(basic)

    r = client.delete(f"/api/v1/privacy/children/{child_id}", headers=h(basic))
    assert r.status_code == 403


def test_privacy_api_delete_and_summary_and_idor():
    """Test privacy API endpoints: summary, delete, IDOR, soft-delete check."""
    basic_a = register_and_login("ptest4@test.com")
    full_a = full_token("ptest4@test.com", basic_a)
    child_a = make_child(full_a)

    r = client.get(f"/api/v1/privacy/children/{child_a}/data-summary", headers=h(full_a))
    assert r.status_code == 200
    body = r.json()
    assert body["child_id"] == child_a
    assert body["voice_notes"]["total"] == 0

    basic_b = register_and_login("ptest5@test.com")
    full_b = full_token("ptest5@test.com", basic_b)

    r = client.delete(f"/api/v1/privacy/children/{child_a}", headers=h(full_b))
    assert r.status_code == 404

    r = client.delete(f"/api/v1/privacy/children/{child_a}", headers=h(full_a))
    assert r.status_code == 200
    body = r.json()
    assert "voice_purged" in body
    assert "artworks" in body
    assert "books" in body

    r = client.get(f"/api/v1/privacy/children/{child_a}/data-summary", headers=h(full_a))
    assert r.status_code == 404
