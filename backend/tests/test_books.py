import tempfile, os
from io import BytesIO
import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from app.models import Base, Project, Story, StoryPage, Illustration, AudioTrack, Book, BookExport
from app.main import app
from app.core.db import get_db
import app.api.books as books_module

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_books.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)
engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)
client = TestClient(app)

class FakeStorage:
    def __init__(self):
        self.objects = {}
    def put_derived(self, key, data, content_type=None):
        self.objects[key] = data
        return key
    def presigned_get_url(self, key, expires_seconds=600):
        return f"https://fake.s3.com/{key}"
    def get_bytes(self, key):
        return self.objects[key]

def png_bytes():
    img = Image.new("RGB", (1, 1), "white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()

def seed_book(db, child_id, status="review", page_count=2, with_media=True):
    project = Project(child_id=child_id)
    db.add(project)
    db.flush()
    story = Story(project_id=project.id, title="My Book", full_text="once upon a time")
    db.add(story)
    db.flush()
    for n in range(1, page_count + 1):
        page = StoryPage(story_id=story.id, page_no=n, text=f"page {n} text", scene_brief={})
        db.add(page)
        db.flush()
        if with_media:
            db.add(Illustration(story_page_id=page.id, version=1, is_current=True, s3_key=f"derived/{child_id}/ill/{page.id}.png", provider="test"))
            db.add(AudioTrack(story_page_id=page.id, version=1, is_current=True, s3_key=f"derived/{child_id}/audio/{page.id}.mp3", provider="test", voice_id="v1", duration_ms=1000, text_hash="h" * 8))
    cover_key = f"derived/{child_id}/book/{story.id}/cover.png"
    book = Book(project_id=project.id, child_id=child_id, title="My Book", cover_s3_key=cover_key, page_count=page_count, status=status)
    db.add(book)
    db.commit()
    return (book.id, story.id, cover_key)

@pytest.fixture(autouse=True)
def use_db():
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
    fake = FakeStorage()
    monkeypatch.setattr(books_module, "get_storage", lambda: fake)
    return fake

def h(token):
    return {"Authorization": f"Bearer {token}"}

def register_and_login(email):
    client.post("/api/v1/auth/register", json={"email": email, "password": "password123", "display_name": "Parent", "consent_child_data": True})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return r.json()["access_token"]

def full_token(email, basic):
    client.post("/api/v1/auth/pin", json={"pin": "1234"}, headers=h(basic))
    r = client.post("/api/v1/auth/pin/verify", json={"pin": "1234"}, headers=h(basic))
    return r.json()["access_token"]

def make_child(token, nickname="Kiddo"):
    r = client.post("/api/v1/children", json={"nickname": nickname, "birth_year_month": "2019-05-01"}, headers=h(token))
    return r.json()["id"]

def test_list_books_visibility():
    """Test that books list respects status visibility."""
    email = "bk1@test.com"
    basic = register_and_login(email)
    full = full_token(email, basic)
    child_id = make_child(basic)
    db = TestingSessionLocal()
    try:
        seed_book(db, child_id, status="published")
        seed_book(db, child_id, status="review")
    finally:
        db.close()
    r = client.get(f"/api/v1/children/{child_id}/books", headers=h(basic))
    assert r.status_code == 200
    books = r.json()
    assert len(books) == 1
    assert books[0]["status"] == "published"
    assert books[0]["cover_url"].startswith("/api/v1/media/")
    r2 = client.get(f"/api/v1/children/{child_id}/books", headers=h(full))
    assert r2.status_code == 200
    assert len(r2.json()) == 2

def test_book_detail_pages_ordered():
    """Test book detail returns pages in order and with media URLs."""
    email = "bk2@test.com"
    basic = register_and_login(email)
    full = full_token(email, basic)
    child_id = make_child(basic)
    db = TestingSessionLocal()
    try:
        book_id, _, _ = seed_book(db, child_id, status="published", page_count=2)
        review_id, _, _ = seed_book(db, child_id, status="review", page_count=1)
    finally:
        db.close()
    r = client.get(f"/api/v1/books/{book_id}", headers=h(basic))
    assert r.status_code == 200
    body = r.json()
    assert [p["page_no"] for p in body["pages"]] == [1, 2]
    for page in body["pages"]:
        assert page["image_url"].startswith("/api/v1/media/")
        assert page["audio_url"].startswith("/api/v1/media/")
    r2 = client.get(f"/api/v1/books/{review_id}", headers=h(basic))
    assert r2.status_code == 404
    r3 = client.get(f"/api/v1/books/{review_id}", headers=h(full))
    assert r3.status_code == 200

def test_other_users_book_404():
    """Test that another user cannot access a book."""
    email_a = "bk3a@test.com"
    basic_a = register_and_login(email_a)
    full_a = full_token(email_a, basic_a)
    child_a = make_child(basic_a)
    db = TestingSessionLocal()
    try:
        book_id, _, _ = seed_book(db, child_a, status="published")
    finally:
        db.close()
    email_b = "bk3b@test.com"
    basic_b = register_and_login(email_b)
    full_b = full_token(email_b, basic_b)
    make_child(basic_b)
    r = client.get(f"/api/v1/books/{book_id}", headers=h(full_b))
    assert r.status_code == 404
    r2 = client.post(f"/api/v1/books/{book_id}/approve", headers=h(full_b))
    assert r2.status_code == 404

def test_approve_flow(monkeypatch):
    """Test approval endpoint enforces parent mode and updates the book. (게이트 ON 상태)"""
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)
    email = "bk4@test.com"
    basic = register_and_login(email)
    full = full_token(email, basic)
    child_id = make_child(basic)
    db = TestingSessionLocal()
    try:
        book_id, _, _ = seed_book(db, child_id, status="review")
    finally:
        db.close()
    r = client.post(f"/api/v1/books/{book_id}/approve", headers=h(basic))
    assert r.status_code == 403
    r2 = client.post(f"/api/v1/books/{book_id}/approve", headers=h(full))
    assert r2.status_code == 200
    assert r2.json()["status"] == "published"
    r3 = client.post(f"/api/v1/books/{book_id}/approve", headers=h(full))
    assert r3.status_code == 409
    db = TestingSessionLocal()
    try:
        book = db.query(Book).filter(Book.id == book_id).first()
        assert book.approved_by is not None
        assert book.approved_at is not None
        assert book.published_at is not None
    finally:
        db.close()

def test_pdf_export_and_reuse():
    """Test PDF export generates and reuses the export."""
    email = "bk5@test.com"
    basic = register_and_login(email)
    full = full_token(email, basic)
    child_id = make_child(basic)
    db = TestingSessionLocal()
    try:
        book_id, story_id, cover_key = seed_book(db, child_id, status="published", page_count=2)
    finally:
        db.close()
    fake = books_module.get_storage()
    fake.objects[cover_key] = png_bytes()
    fake.objects[f"derived/{child_id}/book/{story_id}/page_1.png"] = png_bytes()
    fake.objects[f"derived/{child_id}/book/{story_id}/page_2.png"] = png_bytes()
    r = client.post(f"/api/v1/books/{book_id}/exports/pdf", headers=h(full))
    assert r.status_code == 200
    body = r.json()
    assert body["id"] is not None
    assert body["status"] == "done"
    assert body["download_url"].startswith("/api/v1/media/")
    export_key = f"derived/{child_id}/exports/{book_id}.pdf"
    assert export_key in fake.objects
    assert fake.objects[export_key].startswith(b"%PDF")
    r2 = client.post(f"/api/v1/books/{book_id}/exports/pdf", headers=h(full))
    assert r2.status_code == 200
    assert r2.json()["id"] == body["id"]
    db = TestingSessionLocal()
    try:
        exports = db.query(BookExport).filter(BookExport.book_id == book_id).all()
        assert len(exports) == 1
    finally:
        db.close()

def test_share_gift_link(monkeypatch):
    """Test share endpoint creates a gift link with correct permissions. (게이트 ON 상태)"""
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)
    email = "bk6@test.com"
    basic = register_and_login(email)
    full = full_token(email, basic)
    child_id = make_child(basic)
    db = TestingSessionLocal()
    try:
        pub_book, _, _ = seed_book(db, child_id, status="published")
        rev_book, _, _ = seed_book(db, child_id, status="review")
    finally:
        db.close()
    r = client.post(f"/api/v1/books/{pub_book}/share", headers=h(basic))
    assert r.status_code == 403
    r2 = client.post(f"/api/v1/books/{pub_book}/share", headers=h(full))
    assert r2.status_code == 200
    share_url = r2.json()["share_url"]
    assert share_url.startswith("/gift/")
    r3 = client.get(share_url)
    assert r3.status_code == 200
    assert len(r3.json()["pages"]) > 0
    r4 = client.post(f"/api/v1/books/{rev_book}/share", headers=h(full))
    assert r4.status_code == 200
    rev_share_url = r4.json()["share_url"]
    r5 = client.get(rev_share_url)
    assert r5.status_code == 404
    r6 = client.get("/gift/not.a.token")
    assert r6.status_code == 401


def test_book_seq_ordered_by_creation():
    """3 published books with created_at day 0,1,2. Assert newest-first and seq mapping."""
    from datetime import datetime, timedelta, timezone

    email = "bkseq1@test.com"
    token = register_and_login(email)
    parent_token = full_token(email, token)
    child_id = make_child(parent_token)

    db = TestingSessionLocal()
    try:
        b1, _, _ = seed_book(db, child_id, status="published")
        b2, _, _ = seed_book(db, child_id, status="published")
        b3, _, _ = seed_book(db, child_id, status="published")
        base = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
        for i, bid in enumerate([b1, b2, b3]):
            db.query(Book).filter(Book.id == bid).update({"created_at": base + timedelta(days=i)})
        db.commit()
    finally:
        db.close()

    resp = client.get(f"/api/v1/children/{child_id}/books", headers=h(parent_token))
    assert resp.status_code == 200
    books = resp.json()
    assert len(books) == 3

    # Verify newest-first order
    assert books[0]["id"] == b3
    assert books[1]["id"] == b2
    assert books[2]["id"] == b1

    # Verify seq values: newest=3, middle=2, oldest=1
    seq_by_id = {b["id"]: b["seq"] for b in books}
    assert seq_by_id[b1] == 1
    assert seq_by_id[b2] == 2
    assert seq_by_id[b3] == 3

    # Verify created_at is present
    for book in books:
        assert "created_at" in book
        assert book["created_at"] is not None


def test_book_seq_counts_review_books():
    """Seed 3 books: published(day0), review(day1), published(day2). Child sees only published with seq 1,3."""
    from datetime import datetime, timedelta, timezone

    email = "bkseq2@test.com"
    token = register_and_login(email)
    parent_token = full_token(email, token)
    child_id = make_child(parent_token)

    db = TestingSessionLocal()
    try:
        b1, _, _ = seed_book(db, child_id, status="published")
        b2, _, _ = seed_book(db, child_id, status="review")
        b3, _, _ = seed_book(db, child_id, status="published")
        base = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
        for i, bid in enumerate([b1, b2, b3]):
            db.query(Book).filter(Book.id == bid).update({"created_at": base + timedelta(days=i)})
        db.commit()
    finally:
        db.close()

    # Child (basic token) sees only published books
    resp_child = client.get(f"/api/v1/children/{child_id}/books", headers=h(token))
    assert resp_child.status_code == 200
    child_books = resp_child.json()
    assert len(child_books) == 2
    assert child_books[0]["id"] == b3  # newest published
    assert child_books[1]["id"] == b1  # oldest published
    assert child_books[0]["seq"] == 3
    assert child_books[1]["seq"] == 1

    # Parent (full token) sees all books newest-first
    resp_parent = client.get(f"/api/v1/children/{child_id}/books", headers=h(parent_token))
    assert resp_parent.status_code == 200
    parent_books = resp_parent.json()
    assert len(parent_books) == 3
    assert parent_books[0]["id"] == b3
    assert parent_books[1]["id"] == b2
    assert parent_books[2]["id"] == b1
    assert [b["seq"] for b in parent_books] == [3, 2, 1]


def test_book_detail_has_seq_and_created_at():
    """Seed 2 published books with distinct created_at. Detail response carries seq and created_at."""
    from datetime import datetime, timedelta, timezone

    email = "bkseq3@test.com"
    token = register_and_login(email)
    parent_token = full_token(email, token)
    child_id = make_child(parent_token)

    db = TestingSessionLocal()
    try:
        b1, _, _ = seed_book(db, child_id, status="published")
        b2, _, _ = seed_book(db, child_id, status="published")
        base = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
        for i, bid in enumerate([b1, b2]):
            db.query(Book).filter(Book.id == bid).update({"created_at": base + timedelta(days=i)})
        db.commit()
    finally:
        db.close()

    # b2 is newer (day 1), b1 is older (day 0)
    resp_newer = client.get(f"/api/v1/books/{b2}", headers=h(token))
    assert resp_newer.status_code == 200
    detail_newer = resp_newer.json()
    assert detail_newer["seq"] == 2
    assert detail_newer["created_at"] is not None

    resp_older = client.get(f"/api/v1/books/{b1}", headers=h(token))
    assert resp_older.status_code == 200
    detail_older = resp_older.json()
    assert detail_older["seq"] == 1
    assert detail_older["created_at"] is not None
