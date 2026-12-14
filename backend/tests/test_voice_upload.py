"""음성 파일 첨부 업로드 API 테스트 — POST /api/v1/projects/{pid}/voice-notes/"""

import os
import struct
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.api.voice_notes as voice_notes_module
from app.core.db import get_db
from app.main import app
from app.models import Base
from app.models.creation import VoiceNote
from app.services.media import MAX_AUDIO_BYTES

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_voice_upload.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)

client = TestClient(app)


@pytest.fixture(autouse=True)
def use_db():
    """get_db를 테스트 DB로 오버라이드한다."""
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


class FakeStorage:
    """가짜 스토리지 — 업로드 바이트를 메모리에 담는다."""

    def __init__(self):
        self.objects = {}

    def put_original(self, key, data, content_type):
        self.objects[key] = data
        return key

    def get_bytes(self, key):
        return self.objects[key]


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    """실제 S3/MinIO 대신 가짜 스토리지를 쓴다."""
    fake = FakeStorage()
    monkeypatch.setattr(voice_notes_module, "get_storage", lambda: fake)
    return fake


def wav_bytes(seconds: float = 2.0, sample_rate: int = 8000) -> bytes:
    """44바이트 표준 WAV 헤더 + 무음 PCM 데이터. 8bit mono 라 byte_rate == sample_rate."""
    data_size = int(sample_rate * seconds)
    byte_rate = sample_rate * 1 * 8 // 8
    block_align = 1
    bits_per_sample = 8

    fmt_chunk = struct.pack(
        "<4sIHHIIHH",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
    )

    data_chunk = b"data" + struct.pack("<I", data_size) + b"\x00" * data_size

    riff_size = 36 + data_size
    riff_header = struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE")

    return riff_header + fmt_chunk + data_chunk


def mp3_bytes(seconds: float = 2.0, bitrate_kbps: int = 128) -> bytes:
    """MPEG1 Layer III 128kbps 프레임 헤더 + 패딩. 실제 인코딩이 아니라 길이 추정용 스텁."""
    frame_header = b"\xff\xfb\x90\x00"
    total_size = int(bitrate_kbps * 1000 * seconds / 8)
    padding_size = total_size - len(frame_header)
    return frame_header + b"\x00" * max(0, padding_size)


def h(token: str) -> dict:
    """Authorization 헤더 생성."""
    return {"Authorization": f"Bearer {token}"}


def register_and_login(email: str) -> str:
    """사용자 등록 후 로그인해 액세스 토큰을 반환한다."""
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "password123",
            "display_name": "Parent",
            "consent_child_data": True,
        },
    )
    r = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "password123"},
    )
    return r.json()["access_token"]


def make_child(token: str, nickname: str = "Kiddo"):
    """자녀를 생성해 ID를 반환한다."""
    r = client.post(
        "/api/v1/children",
        headers=h(token),
        json={"nickname": nickname, "birth_year_month": "2019-05-01"},
    )
    return r.json()["id"]


def make_project(token: str, child_id):
    """프로젝트를 생성해 ID를 반환한다."""
    r = client.post(
        f"/api/v1/children/{child_id}/projects/",
        headers=h(token),
        json={"title_hint": "테스트"},
    )
    return r.json()["id"]


def test_upload_mp3_success():
    """mp3 파일 첨부 업로드가 201로 저장된다."""
    token = register_and_login("voice_up_mp3@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    data = mp3_bytes(5)
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("story.mp3", data, "audio/mpeg")},
        data={"duration_seconds": "5"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["duration_seconds"] == 5
    assert body["duration_estimated"] is False

    db = TestingSessionLocal()
    try:
        voice_note = db.query(VoiceNote).filter(VoiceNote.id == body["id"]).first()
        assert voice_note is not None
        assert voice_note.s3_key_original.endswith(".mp3")
    finally:
        db.close()


def test_duration_omitted_is_estimated():
    """duration_seconds 를 안 보내면 서버가 추정해 채운다."""
    token = register_and_login("voice_up_est@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    data = wav_bytes(4.0)
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("note.wav", data, "audio/wav")},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["duration_estimated"] is True
    assert 3 <= body["duration_seconds"] <= 5


def test_duration_over_limit_rejected():
    """181초를 명시하면 413으로 막는다."""
    token = register_and_login("voice_up_long@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    data = wav_bytes(0.5)
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("note.wav", data, "audio/wav")},
        data={"duration_seconds": "181"},
    )
    assert r.status_code == 413, r.text


def test_unsupported_extension_rejected():
    """오디오가 아닌 확장자는 415로 막는다."""
    token = register_and_login("voice_up_txt@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("note.txt", b"hello", "text/plain")},
        data={"duration_seconds": "3"},
    )
    assert r.status_code == 415, r.text


def test_aac_rejected_with_hint():
    """전사 불가 형식(aac)은 대안 형식을 안내하며 415로 막는다."""
    token = register_and_login("voice_up_aac@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("story.aac", b"\x00" * 1000, "audio/aac")},
        data={"duration_seconds": "3"},
    )
    assert r.status_code == 415, r.text
    assert "mp3" in r.json()["detail"].lower()


def test_too_large_rejected():
    """크기 상한을 넘으면 413으로 막는다."""
    token = register_and_login("voice_up_big@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    data = b"\x00" * (MAX_AUDIO_BYTES + 1)
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("big.wav", data, "audio/wav")},
        data={"duration_seconds": "5"},
    )
    assert r.status_code == 413, r.text


def test_webm_recording_regression():
    """기존 브라우저 녹음(webm + duration 명시) 경로 회귀."""
    token = register_and_login("voice_up_webm@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    webm_data = b"\x1a\x45\xdf\xa3" + b"\x00" * 5000
    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("rec.webm", webm_data, "audio/webm")},
        data={"duration_seconds": "12"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["duration_seconds"] == 12
    assert body["duration_estimated"] is False


def test_content_type_mismatch_uses_extension():
    """모바일이 엉뚱한 content-type 을 보내도 확장자를 우선한다."""
    token = register_and_login("voice_up_ctmismatch@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    r = client.post(
        f"/api/v1/projects/{project_id}/voice-notes/",
        headers=h(token),
        files={"file": ("voice.m4a", b"\x00" * 2000, "application/octet-stream")},
        data={"duration_seconds": "7"},
    )
    assert r.status_code == 201, r.text


def test_other_users_project_404():
    """타인 프로젝트에는 업로드할 수 없다."""
    token_a = register_and_login("voice_up_a@test.com")
    child_a = make_child(token_a, "A아이")
    project_a = make_project(token_a, child_a)

    token_b = register_and_login("voice_up_b@test.com")

    data = wav_bytes(2.0)
    r = client.post(
        f"/api/v1/projects/{project_a}/voice-notes/",
        headers=h(token_b),
        files={"file": ("note.wav", data, "audio/wav")},
        data={"duration_seconds": "2"},
    )
    assert r.status_code == 404, r.text
