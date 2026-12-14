import io
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from botocore.exceptions import ClientError
from fastapi import HTTPException
from app.main import app
from app.core.security import create_access_token
from app.core.storage import media_url
import app.api.media as media_module
import app.api.artworks as artworks_module

client = TestClient(app)


class FakeStorage:
    """가짜 스토리지 구현"""
    def __init__(self):
        self.objects = {}

    def get_bytes(self, key):
        # 실제 boto3는 키 없음 시 ClientError(NoSuchKey)를 던지므로 동일하게 모방
        if key not in self.objects:
            raise ClientError(
                {
                    "Error": {"Code": "NoSuchKey", "Message": "The specified key does not exist."},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "GetObject",
            )
        return self.objects[key]


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    """모든 테스트에서 가짜 스토리지를 사용"""
    fake = FakeStorage()
    monkeypatch.setattr(media_module, "get_storage", lambda: fake)
    return fake


def png_bytes():
    """1x1 RGB PNG 바이트 생성"""
    img = Image.new("RGB", (1, 1), color="red")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def media_token(key, minutes=60):
    """미디어 토큰 생성"""
    return create_access_token(key, "media", minutes)


def test_valid_token_returns_bytes(fake_storage):
    """유효한 토큰으로 미디어 바이트 반환"""
    key = "originals/c1/a1.png"
    fake_storage.objects[key] = png_bytes()
    r = client.get(f"/api/v1/media/{key}", params={"t": media_token(key)})
    assert r.status_code == 200
    assert r.content == png_bytes()
    assert r.headers["content-type"].startswith("image/png")
    assert "private" in r.headers["cache-control"]


def test_missing_token_forbidden(fake_storage):
    """토큰 없이 요청하면 403 반환"""
    key = "originals/c1/a1.png"
    fake_storage.objects[key] = png_bytes()
    r = client.get(f"/api/v1/media/{key}")
    assert r.status_code == 403


def test_token_for_other_key_forbidden(fake_storage):
    """다른 키에 대한 토큰으로 요청하면 403 반환"""
    key = "originals/c1/a1.png"
    fake_storage.objects[key] = png_bytes()
    other_key = "originals/c1/OTHER.png"
    tok = media_token(other_key)
    r = client.get(f"/api/v1/media/{key}", params={"t": tok})
    assert r.status_code == 403


def test_expired_token_forbidden(fake_storage):
    """만료된 토큰으로 요청하면 403 반환"""
    key = "originals/c1/a1.png"
    fake_storage.objects[key] = png_bytes()
    tok = create_access_token(key, "media", -1)
    r = client.get(f"/api/v1/media/{key}", params={"t": tok})
    assert r.status_code == 403


def test_wrong_scope_forbidden(fake_storage):
    """잘못된 스코프의 토큰으로 요청하면 403 반환"""
    key = "originals/c1/a1.png"
    fake_storage.objects[key] = png_bytes()
    tok = create_access_token(key, "parent_full", 60)
    r = client.get(f"/api/v1/media/{key}", params={"t": tok})
    assert r.status_code == 403


def test_missing_key_404(fake_storage):
    """스토리지에 없는 키로 요청하면 404 반환"""
    key = "originals/c1/nonexistent.png"
    tok = media_token(key)
    r = client.get(f"/api/v1/media/{key}", params={"t": tok})
    assert r.status_code == 404


def test_path_traversal_rejected():
    """경로 순회 공격 거부"""
    from app.api.media import get_media
    bad_paths = [
        "../etc/passwd",
        "originals/../../secret.png",
        "/etc/passwd",
        "a\\b"
    ]
    for bad in bad_paths:
        with pytest.raises(HTTPException) as exc:
            get_media(bad, t=media_token(bad))
        assert exc.value.status_code == 400


def test_media_url_helper_shape():
    """media_url 헬퍼가 올바른 형태의 상대 URL 반환"""
    u = media_url("derived/c1/x/enhanced.png")
    assert u.startswith("/api/v1/media/derived/c1/x/enhanced.png?t=")
    assert not u.startswith("http")
    assert media_url("") == ""


def test_media_url_roundtrip(fake_storage):
    """media_url으로 생성된 URL이 엔드포인트에서 수락됨"""
    key = "derived/c1/x/enhanced.png"
    data = png_bytes()
    fake_storage.objects[key] = data
    url = media_url(key)
    r = client.get(url)
    assert r.status_code == 200
    assert r.content == data


def test_artwork_response_urls_are_same_origin():
    """ArtworkResponse URL이 같은 출처 상대 경로"""
    class StubArtwork:
        id = "a1"
        project_id = "p1"
        child_id = "c1"
        width = 10
        height = 10
        content_hash = "h" * 8
        s3_key_original = "originals/c1/a1.png"
        s3_key_thumb = "derived/c1/a1/thumb.png"
        understanding = None

    resp = artworks_module._to_response(StubArtwork(), storage=None, order=0)
    assert resp.original_url.startswith("/api/v1/media/")
    assert resp.thumb_url.startswith("/api/v1/media/")


def test_audio_and_pdf_content_types(fake_storage):
    """오디오 및 PDF 콘텐츠 타입 반환"""
    mp3_key = "derived/c1/x.mp3"
    pdf_key = "derived/c1/x.pdf"
    fake_storage.objects[mp3_key] = b"fake mp3 data"
    fake_storage.objects[pdf_key] = b"fake pdf data"

    r_mp3 = client.get(f"/api/v1/media/{mp3_key}", params={"t": media_token(mp3_key)})
    assert r_mp3.status_code == 200
    assert r_mp3.headers["content-type"].startswith("audio/mpeg")

    r_pdf = client.get(f"/api/v1/media/{pdf_key}", params={"t": media_token(pdf_key)})
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"].startswith("application/pdf")
