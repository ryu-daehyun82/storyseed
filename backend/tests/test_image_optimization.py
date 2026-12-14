"""이미지 전송 최적화(WebP·썸네일·캐시)와 책 목록 페이징 테스트.

가장 중요한 계약은 하위호환이다: 기존 `.png` 키와 `s3_key_thumb`가 NULL인 700행이
계속 정상 서빙·폴백되어야 한다.
"""

import tempfile, os
from io import BytesIO
from datetime import datetime, timezone, timedelta
import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from app.models import Base, Project, Story, StoryPage, Illustration, Book
from app.main import app
from app.core.db import get_db
import app.api.books as books_module
import app.api.media as media_module
from app.core.security import create_access_token
from app.core.storage import media_url
from app.core.imaging import to_webp_bytes, make_thumb_bytes, swap_ext, thumb_key_for, THUMB_MAX_EDGE
from app.engines.illustration import illustration_key, sheet_key, enhanced_artwork_key

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_image_opt.db")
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
def fake_books_storage(monkeypatch):
    fake = FakeStorage()
    monkeypatch.setattr(books_module, "get_storage", lambda: fake)
    return fake


def h(token):
    return {"Authorization": f"Bearer {token}"}


def register_and_login(email):
    client.post("/api/v1/auth/register", json={"email": email, "password": "password123", "display_name": "Parent", "consent_child_data": True})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return r.json()["access_token"]


def make_child(token, nickname="Kiddo"):
    r = client.post("/api/v1/children", json={"nickname": nickname, "birth_year_month": "2019-05-01"}, headers=h(token))
    return r.json()["id"]


def gradient_image(size=512):
    """부드러운 그라데이션 — PNG가 가장 불리하고 WebP가 유리한, 삽화와 비슷한 특성."""
    return Image.linear_gradient("L").resize((size, size)).convert("RGB")


def png_bytes(size=512):
    buf = BytesIO()
    gradient_image(size).save(buf, format="PNG")
    return buf.getvalue()


def webp_bytes(size=512):
    buf = BytesIO()
    gradient_image(size).save(buf, format="WEBP", quality=90)
    return buf.getvalue()


def seed_book(db, child_id, *, status="published", page_count=2, ext="png", with_thumb=False, created_at=None, title="My Book"):
    """책 한 권을 씨딩한다. ext로 레거시(png)/신규(webp)를 구분하고, with_thumb로 썸네일 유무를 만든다."""
    project = Project(child_id=child_id)
    db.add(project)
    db.flush()
    story = Story(project_id=project.id, title=title, full_text="once upon a time")
    db.add(story)
    db.flush()
    for n in range(1, page_count + 1):
        page = StoryPage(story_id=story.id, page_no=n, text=f"page {n} text", scene_brief={})
        db.add(page)
        db.flush()
        ill_kwargs = {
            "story_page_id": page.id,
            "version": 1,
            "is_current": True,
            "s3_key": f"derived/{child_id}/illustrations/{page.id}/v1.{ext}",
            "provider": "test",
            "status": "accepted",
        }
        if with_thumb:
            ill_kwargs["s3_key_thumb"] = f"derived/{child_id}/illustrations/{page.id}/v1_thumb.webp"
        db.add(Illustration(**ill_kwargs))
    cover_key = f"derived/{child_id}/book/{story.id}/cover.{ext}"
    book_kwargs = {
        "project_id": project.id,
        "child_id": child_id,
        "title": title,
        "cover_s3_key": cover_key,
        "page_count": page_count,
        "status": status,
    }
    if created_at is not None:
        book_kwargs["created_at"] = created_at
    book = Book(**book_kwargs)
    db.add(book)
    db.commit()
    return (book.id, story.id, cover_key)


class TestIllustrationKeyFormat:
    """삽화 키 형식 테스트."""

    def test_illustration_key_is_webp(self):
        """신규 삽화 키는 .webp로 끝난다."""
        assert illustration_key("c1", "p1", 1).endswith(".webp")

    def test_sheet_and_enhanced_keys_stay_png(self):
        """내부 참조(시트)와 중간 마스터(보정본)는 PNG 유지 — 회귀 방지."""
        assert sheet_key("c1", "ch1", "front").endswith(".png")
        assert enhanced_artwork_key("c1", "a1").endswith(".png")


class TestImageConversion:
    """이미지 변환 및 최적화 테스트."""

    def test_to_webp_is_smaller_and_keeps_resolution(self):
        """WebP 변환본은 PNG보다 작고 해상도를 그대로 유지한다."""
        png = png_bytes()
        webp = to_webp_bytes(png)
        assert len(webp) < len(png)
        img = Image.open(BytesIO(webp))
        assert img.format == "WEBP"
        assert img.size == (512, 512)

    def test_thumb_is_smaller_and_bounded(self):
        """썸네일은 원본보다 작고 긴 변이 THUMB_MAX_EDGE를 넘지 않으며 비율을 지킨다."""
        source = webp_bytes(1024)
        thumb = make_thumb_bytes(source)
        assert len(thumb) < len(source)
        img = Image.open(BytesIO(thumb))
        assert max(img.size) <= THUMB_MAX_EDGE
        assert img.size[0] == img.size[1]


class TestKeyDerivation:
    """키 파생 함수 테스트."""

    def test_key_derivation(self):
        """thumb_key_for / swap_ext가 규약대로 키를 만든다."""
        assert thumb_key_for("a/b/v1.webp") == "a/b/v1_thumb.webp"
        assert thumb_key_for("a/b/cover.webp") == "a/b/cover_thumb.webp"
        assert swap_ext("a/b/v1.png") == "a/b/v1.webp"
        assert swap_ext("a/b/v1") == "a/b/v1.webp"


class TestMediaEndpoint:
    """미디어 프록시 테스트."""

    def test_legacy_png_key_still_served_as_png(self, monkeypatch):
        """레거시 PNG 키는 여전히 image/png으로 정상 서빙된다 (가장 중요한 하위호환)."""
        fake = FakeStorage()
        key = "derived/c1/illustrations/p1/v1.png"
        fake.objects[key] = png_bytes()
        monkeypatch.setattr(media_module, "get_storage", lambda: fake)
        token = create_access_token(key, "media", 60)
        r = client.get(f"/api/v1/media/{key}?t={token}")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/png")
        assert Image.open(BytesIO(r.content)).format == "PNG"

    def test_new_webp_key_served_as_webp(self, monkeypatch):
        """신규 WebP 키는 image/webp으로 서빙된다."""
        fake = FakeStorage()
        key = "derived/c1/illustrations/p1/v1.webp"
        fake.objects[key] = webp_bytes()
        monkeypatch.setattr(media_module, "get_storage", lambda: fake)
        token = create_access_token(key, "media", 60)
        r = client.get(f"/api/v1/media/{key}?t={token}")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/webp")
        assert Image.open(BytesIO(r.content)).format == "WEBP"

    def test_media_cache_header_immutable(self, monkeypatch):
        """미디어 응답 Cache-Control은 private · immutable · max-age=604800이다."""
        fake = FakeStorage()
        key = "derived/c1/illustrations/p1/v1.webp"
        fake.objects[key] = webp_bytes()
        monkeypatch.setattr(media_module, "get_storage", lambda: fake)
        token = create_access_token(key, "media", 60)
        r = client.get(f"/api/v1/media/{key}?t={token}")
        cache_control = r.headers.get("cache-control", "")
        assert "private" in cache_control
        assert "immutable" in cache_control
        assert "max-age=604800" in cache_control

    def test_media_url_stable_and_empty_key(self):
        """media_url은 같은 키에 대해 같은 URL을 낸다(캐시 적중의 전제). 빈 키는 빈 문자열."""
        k = "some/key/file.webp"
        assert media_url(k) == media_url(k)
        assert media_url("") == ""


class TestBookDetailThumbUrl:
    """책 상세의 페이지 썸네일 URL 테스트."""

    def test_book_detail_thumb_url_none_for_legacy_rows(self):
        """s3_key_thumb가 NULL인 기존 행은 thumb_url이 None이고 image_url로 폴백한다."""
        token = register_and_login("imgopt1@test.com")
        child_id = make_child(token, "Legacy")
        db = TestingSessionLocal()
        try:
            book_id, _, _ = seed_book(db, child_id, ext="png", with_thumb=False)
        finally:
            db.close()
        r = client.get(f"/api/v1/books/{book_id}", headers=h(token))
        assert r.status_code == 200
        pages = r.json()["pages"]
        assert pages
        for page in pages:
            assert page["image_url"] is not None
            assert page["thumb_url"] is None

    def test_book_detail_thumb_url_present_for_new_rows(self):
        """신규 행은 thumb_url이 채워진다."""
        token = register_and_login("imgopt2@test.com")
        child_id = make_child(token, "Modern")
        db = TestingSessionLocal()
        try:
            book_id, _, _ = seed_book(db, child_id, ext="webp", with_thumb=True)
        finally:
            db.close()
        r = client.get(f"/api/v1/books/{book_id}", headers=h(token))
        assert r.status_code == 200
        pages = r.json()["pages"]
        assert pages
        for page in pages:
            assert page["thumb_url"] is not None
            assert page["thumb_url"].startswith("/api/v1/media/")
            assert "_thumb.webp" in page["thumb_url"]


class TestCoverThumbUrl:
    """표지 썸네일 URL 테스트."""

    def test_cover_thumb_url_present_for_backfilled_png_cover(self):
        """백필된 .png 표지는 형제 키 규약으로 cover_thumb.webp URL을 노출한다."""
        token = register_and_login("imgopt3@test.com")
        child_id = make_child(token, "LegacyCover")
        db = TestingSessionLocal()
        try:
            seed_book(db, child_id, ext="png", with_thumb=False)
        finally:
            db.close()
        r = client.get(f"/api/v1/children/{child_id}/books", headers=h(token))
        assert r.status_code == 200
        books = r.json()
        assert len(books) > 0
        assert books[0]["cover_thumb_url"] is not None
        assert "cover_thumb.webp" in books[0]["cover_thumb_url"]

    def test_cover_thumb_url_present_for_webp_cover(self):
        """신규 .webp 표지는 cover_thumb.webp URL을 규약으로 유도한다."""
        token = register_and_login("imgopt4@test.com")
        child_id = make_child(token, "ModernCover")
        db = TestingSessionLocal()
        try:
            seed_book(db, child_id, ext="webp", with_thumb=True)
        finally:
            db.close()
        r = client.get(f"/api/v1/children/{child_id}/books", headers=h(token))
        assert r.status_code == 200
        books = r.json()
        assert len(books) > 0
        assert books[0]["cover_thumb_url"] is not None
        assert "cover_thumb.webp" in books[0]["cover_thumb_url"]


class TestBooksListPagination:
    """책 목록 페이징 테스트."""

    def test_books_list_pagination_limit_offset(self):
        """limit/offset으로 페이징되고 총계·다음 페이지 유무가 헤더로 온다."""
        db = TestingSessionLocal()
        try:
            token = register_and_login("imgopt5@test.com")
            child_id = make_child(token, "Pagination")
            for i in range(5):
                seed_book(
                    db,
                    child_id,
                    status="published",
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=i),
                )

            r = client.get(f"/api/v1/children/{child_id}/books?limit=2&offset=0", headers=h(token))
            assert r.status_code == 200
            assert len(r.json()) == 2
            assert r.headers["x-total-count"] == "5"
            assert r.headers["x-has-more"] == "true"

            r = client.get(f"/api/v1/children/{child_id}/books?limit=2&offset=4", headers=h(token))
            assert r.status_code == 200
            assert len(r.json()) == 1
            assert r.headers["x-has-more"] == "false"
        finally:
            db.close()

    def test_books_list_without_params_backward_compatible(self):
        """파라미터 없이 호출해도 깨지지 않는다(기본 limit 20)."""
        db = TestingSessionLocal()
        try:
            token = register_and_login("imgopt6@test.com")
            child_id = make_child(token, "NoParams")
            seed_book(db, child_id, status="published")

            r = client.get(f"/api/v1/children/{child_id}/books", headers=h(token))
            assert r.status_code == 200
            assert isinstance(r.json(), list)
            assert len(r.json()) == 1
        finally:
            db.close()

    def test_books_list_order_preserved_across_pages(self):
        """페이지를 넘겨도 최신순 정렬이 유지된다."""
        db = TestingSessionLocal()
        try:
            token = register_and_login("imgopt7@test.com")
            child_id = make_child(token, "Order")
            for i in range(5):
                seed_book(
                    db,
                    child_id,
                    status="published",
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=i),
                )

            r = client.get(f"/api/v1/children/{child_id}/books?limit=100", headers=h(token))
            all_ids = [book["id"] for book in r.json()]

            page_ids = []
            for offset in (0, 2, 4):
                r = client.get(
                    f"/api/v1/children/{child_id}/books?limit=2&offset={offset}", headers=h(token)
                )
                page_ids.extend([book["id"] for book in r.json()])

            assert page_ids == all_ids
        finally:
            db.close()

    def test_books_list_edge_cases(self):
        """0건 / limit 초과 경계값."""
        db = TestingSessionLocal()
        try:
            token = register_and_login("imgopt8@test.com")

            empty_child_id = make_child(token, "Empty")
            r = client.get(f"/api/v1/children/{empty_child_id}/books", headers=h(token))
            assert r.status_code == 200
            assert r.json() == []
            assert r.headers["x-total-count"] == "0"
            assert r.headers["x-has-more"] == "false"

            three_child_id = make_child(token, "Three")
            for _ in range(3):
                seed_book(db, three_child_id, status="published")

            r = client.get(f"/api/v1/children/{three_child_id}/books?limit=100", headers=h(token))
            assert r.status_code == 200
            assert len(r.json()) == 3
            assert r.headers["x-has-more"] == "false"
        finally:
            db.close()
