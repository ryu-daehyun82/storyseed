import os
import tempfile
from io import BytesIO
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from PIL import Image

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_reuse_artworks.db")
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

from app.core.storage import ImmutableKeyError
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
    """색마다 다른 content_hash를 만들기 위한 1x1 PNG."""
    img = Image.new("RGB", (1, 1), color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def setup_user_child_project(email):
    """유저 등록·로그인·자녀 생성·프로젝트 생성. (token, child_id, project_id) 반환."""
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


def create_extra_project(child_id):
    """같은 자녀의 두 번째 프로젝트를 DB로 직접 생성."""
    db = TestingSessionLocal()
    try:
        project = Project(child_id=child_id)
        db.add(project)
        db.commit()
        return project.id
    finally:
        db.close()


def upload_many(token, project_id, datas):
    """멀티 파일 업로드. 응답 본문은 ArtworkResponse의 JSON 배열."""
    return client.post(
        f"/api/v1/projects/{project_id}/artworks",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", (f"art{i}.png", BytesIO(d), "image/png")) for i, d in enumerate(datas)],
    )


def uploaded_ids(resp):
    return [a["id"] for a in resp.json()]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def post_from_artworks(token, child_id, payload):
    return client.post(
        f"/api/v1/children/{child_id}/projects/from-artworks",
        headers=auth(token),
        json=payload,
    )


def set_artwork_understanding(artwork_id, data):
    """Artwork의 understanding(그림 분석 결과)을 직접 심어 둔다."""
    db = TestingSessionLocal()
    try:
        artwork = db.query(Artwork).filter(Artwork.id == artwork_id).first()
        artwork.understanding = data
        db.commit()
    finally:
        db.close()


def get_project_artworks_ordered(project_id):
    """프로젝트의 살아있는 Artwork를 이야기 순서(created_at asc)대로 조회."""
    db = TestingSessionLocal()
    try:
        artworks = db.query(Artwork).filter(
            Artwork.project_id == project_id,
            Artwork.deleted_at.is_(None)
        ).order_by(Artwork.created_at.asc(), Artwork.id.asc()).all()
        return [
            {
                "id": a.id,
                "project_id": a.project_id,
                "child_id": a.child_id,
                "s3_key_original": a.s3_key_original,
                "s3_key_normalized": a.s3_key_normalized,
                "s3_key_thumb": a.s3_key_thumb,
                "content_hash": a.content_hash,
                "width": a.width,
                "height": a.height,
                "has_face_photo": a.has_face_photo,
                "understanding": a.understanding,
            }
            for a in artworks
        ]
    finally:
        db.close()


def get_project_details(project_id):
    """프로젝트의 원본 스냅샷(제목·상태·옵션)."""
    db = TestingSessionLocal()
    try:
        project = db.query(Project).filter(Project.id == project_id).first()
        return {
            "title_hint": project.title_hint,
            "status": project.status,
            "options": dict(project.options) if project.options else project.options,
        }
    finally:
        db.close()


def test_create_from_two_artworks():
    """원화 2장을 골라 새 프로젝트를 만들면 같은 스토리지 키를 재사용한 새 Artwork 2행이 생긴다."""
    token, child_id, project_id = setup_user_child_project("reuse_two@example.com")
    resp = upload_many(token, project_id, [make_png_bytes_color((255, 0, 0)), make_png_bytes_color((0, 0, 255))])
    assert resp.status_code == 201
    ids = uploaded_ids(resp)
    assert len(ids) == 2
    src = get_project_artworks_ordered(project_id)
    src_keys = [a["s3_key_original"] for a in src]
    r = post_from_artworks(token, child_id, {"artwork_ids": ids})
    assert r.status_code == 201
    data = r.json()
    assert data["artwork_count"] == 2
    new_pid = data["id"]
    assert new_pid != project_id
    new = get_project_artworks_ordered(new_pid)
    assert len(new) == 2
    assert [a["s3_key_original"] for a in new] == src_keys
    assert all(a["id"] not in ids for a in new)
    assert all(a["project_id"] == new_pid for a in new)


def test_understanding_and_enhanced_key_copied():
    """그림 분석 결과(understanding)와 보정본 키(enhanced_key)를 그대로 복사해 재분석 비용을 아낀다."""
    token, child_id, project_id = setup_user_child_project("reuse_understanding@example.com")
    resp = upload_many(token, project_id, [make_png_bytes_color((0, 255, 0))])
    assert resp.status_code == 201
    aid = uploaded_ids(resp)[0]
    understanding = {"summary": "빨간 용", "enhanced_key": "derived/enh/red_dragon.png"}
    set_artwork_understanding(aid, understanding)
    r = post_from_artworks(token, child_id, {"artwork_ids": [aid]})
    assert r.status_code == 201
    new_pid = r.json()["id"]
    new = get_project_artworks_ordered(new_pid)
    assert len(new) == 1
    assert new[0]["understanding"] == understanding
    assert new[0]["understanding"]["enhanced_key"] == "derived/enh/red_dragon.png"
    src = get_project_artworks_ordered(project_id)
    assert src[0]["understanding"] == understanding


def test_other_users_artwork_404():
    """타인의 원화 id로는 만들 수 없다(404)."""
    token_a, child_id_a, project_id_a = setup_user_child_project("reuse_owner_a@example.com")
    token_b, child_id_b, project_id_b = setup_user_child_project("reuse_owner_b@example.com")
    resp = upload_many(token_b, project_id_b, [make_png_bytes_color((255, 255, 0))])
    assert resp.status_code == 201
    b_aid = uploaded_ids(resp)[0]
    r = post_from_artworks(token_a, child_id_a, {"artwork_ids": [b_aid]})
    assert r.status_code == 404


def test_more_than_six_artworks_400():
    """7장 이상은 400."""
    token, child_id, project_id = setup_user_child_project("reuse_seven@example.com")
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (255, 0, 255), (0, 255, 255)]
    resp = upload_many(token, project_id, [make_png_bytes_color(c) for c in colors])
    assert resp.status_code == 201
    ids = uploaded_ids(resp)
    pid2 = create_extra_project(child_id)
    resp2 = upload_many(token, pid2, [make_png_bytes_color((0, 0, 0))])
    assert resp2.status_code == 201
    ids += uploaded_ids(resp2)
    assert len(ids) == 7
    r = post_from_artworks(token, child_id, {"artwork_ids": ids})
    assert r.status_code == 400


def test_empty_artwork_ids_422():
    """빈 배열은 422."""
    token, child_id, project_id = setup_user_child_project("reuse_empty@example.com")
    r = post_from_artworks(token, child_id, {"artwork_ids": []})
    assert r.status_code == 422


def test_source_untouched():
    """원본 프로젝트/원화는 어떤 것도 변하지 않는다."""
    token, child_id, project_id = setup_user_child_project("reuse_untouched@example.com")
    resp = upload_many(token, project_id, [make_png_bytes_color((255, 128, 0)), make_png_bytes_color((128, 0, 255))])
    assert resp.status_code == 201
    ids = uploaded_ids(resp)
    before_project = get_project_details(project_id)
    before_arts = get_project_artworks_ordered(project_id)
    r = post_from_artworks(token, child_id, {"artwork_ids": ids, "title_hint": "새 이야기"})
    assert r.status_code == 201
    after_project = get_project_details(project_id)
    after_arts = get_project_artworks_ordered(project_id)
    assert after_project == before_project
    assert after_arts == before_arts
    assert len(after_arts) == 2


def test_artwork_mode_and_lesson_applied():
    """artwork_mode·lesson·title_hint가 새 프로젝트에 그대로 반영된다."""
    token, child_id, project_id = setup_user_child_project("reuse_options@example.com")
    resp = upload_many(token, project_id, [make_png_bytes_color((10, 20, 30))])
    assert resp.status_code == 201
    ids = uploaded_ids(resp)
    r = post_from_artworks(token, child_id, {"artwork_ids": ids, "title_hint": "용기 이야기", "artwork_mode": "preserve", "lesson": {"tags": ["용기"]}})
    assert r.status_code == 201
    new_pid = r.json()["id"]
    lst = client.get(f"/api/v1/children/{child_id}/projects/", headers=auth(token))
    assert lst.status_code == 200
    proj = next(p for p in lst.json() if p["id"] == new_pid)
    assert proj["artwork_mode"] == "preserve"
    assert proj["lesson"] == {"tags": ["용기"]}
    assert proj["title_hint"] == "용기 이야기"
