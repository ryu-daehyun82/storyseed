"""텍스트 파일 첨부 API 테스트 — POST /api/v1/projects/{pid}/voice-notes/text-file"""

import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import get_db
from app.main import app
from app.models import Base
from app.models.creation import VoiceNote
from app.services.media import MAX_TEXT_BYTES, MAX_TEXT_CHARS

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_text_file_upload.db")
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


def h(token):
    return {"Authorization": f"Bearer {token}"}


def register_and_login(email):
    client.post("/api/v1/auth/register", json={
        "email": email,
        "password": "password123",
        "display_name": "Parent",
        "consent_child_data": True,
    })
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return r.json()["access_token"]


def make_child(token, nickname="Kiddo"):
    r = client.post(
        "/api/v1/children",
        json={"nickname": nickname, "birth_year_month": "2019-05-01"},
        headers=h(token),
    )
    return r.json()["id"]


def make_project(token, child_id):
    r = client.post(
        f"/api/v1/children/{child_id}/projects/",
        json={"title_hint": "테스트"},
        headers=h(token),
    )
    return r.json()["id"]


URL = "/api/v1/projects/{pid}/voice-notes/text-file"


def upload(token, project_id, filename, raw: bytes, content_type="text/plain", by=None):
    """text-file 엔드포인트에 multipart 업로드한다."""
    data = {}
    if by is not None:
        data["by"] = by

    return client.post(
        URL.format(pid=project_id),
        files={"file": (filename, raw, content_type)},
        headers=h(token),
        data=data if data else None,
    )


def test_utf8_txt_upload():
    """UTF-8 텍스트 파일을 올리면 본문이 그대로 저장된다."""
    token = register_and_login("txtfile_1@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    content = "옛날 옛적에 용이 살았어요".encode("utf-8")
    r = upload(token, project_id, "story.txt", content)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["transcript"] == "옛날 옛적에 용이 살았어요"
    assert body["truncated"] is False
    assert body["duration_seconds"] == 0

    # 원본 파일은 스토리지에 저장하지 않는다
    db = TestingSessionLocal()
    try:
        voice_note = db.query(VoiceNote).filter_by(id=body["id"]).first()
        assert voice_note is not None
        assert voice_note.s3_key_original == ""
    finally:
        db.close()


def test_cp949_txt_upload():
    """cp949(한국어 메모장) 인코딩 파일도 정상 디코딩된다."""
    token = register_and_login("txtfile_2@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    content = "한글 메모장 이야기".encode("cp949")
    r = upload(token, project_id, "memo.txt", content)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["transcript"] == "한글 메모장 이야기"


def test_md_allowed():
    """마크다운(.md) 파일도 허용한다."""
    token = register_and_login("txtfile_3@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    content = "# 제목\n\n이야기 본문".encode("utf-8")
    r = upload(token, project_id, "story.md", content)

    assert r.status_code == 201, r.text
    body = r.json()
    assert "이야기 본문" in body["transcript"]


def test_pdf_rejected():
    """지원하지 않는 확장자(.pdf)는 415로 막는다."""
    token = register_and_login("txtfile_4@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    r = upload(token, project_id, "story.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

    assert r.status_code == 415, r.text


def test_too_large_rejected():
    """1MB를 넘는 글 파일은 413으로 막는다."""
    token = register_and_login("txtfile_5@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    content = b"a" * (MAX_TEXT_BYTES + 1)
    r = upload(token, project_id, "big.txt", content)

    assert r.status_code == 413, r.text


def test_truncated_over_limit():
    """2000자를 넘으면 앞부분만 저장하고 truncated=true 로 알린다."""
    token = register_and_login("txtfile_6@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    content = ("가" * (MAX_TEXT_CHARS + 1)).encode("utf-8")
    r = upload(token, project_id, "long.txt", content)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["truncated"] is True
    assert len(body["transcript"]) == MAX_TEXT_CHARS

    db = TestingSessionLocal()
    try:
        voice_note = db.query(VoiceNote).filter_by(id=body["id"]).first()
        assert voice_note is not None
        assert len(voice_note.transcript) == MAX_TEXT_CHARS
    finally:
        db.close()


def test_blank_file_rejected():
    """공백만 있는 파일은 422로 막는다."""
    token = register_and_login("txtfile_7@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    r = upload(token, project_id, "blank.txt", b"   \n\n\t  \n")

    assert r.status_code == 422, r.text


def test_crlf_and_blank_lines_normalized():
    """BOM 제거·CRLF→LF·연속 빈 줄 축약이 적용된다."""
    token = register_and_login("txtfile_8@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    content = b"\xef\xbb\xbf" + "첫 줄\r\n\r\n\r\n\r\n둘째 줄\r\n".encode("utf-8")
    r = upload(token, project_id, "norm.txt", content)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["transcript"] == "첫 줄\n\n둘째 줄"


def test_by_parent_form_field():
    """by 폼 필드를 함께 보내도 정상 저장된다."""
    token = register_and_login("txtfile_9@test.com")
    child_id = make_child(token)
    project_id = make_project(token, child_id)

    r = upload(token, project_id, "story.txt", "부모가 입력한 이야기".encode("utf-8"), by="child")

    assert r.status_code == 201, r.text


def test_other_users_project_404():
    """타인 프로젝트에는 올릴 수 없다."""
    token_a = register_and_login("txtfile_a@test.com")
    child_id_a = make_child(token_a, "A아이")
    project_id_a = make_project(token_a, child_id_a)

    token_b = register_and_login("txtfile_b@test.com")

    r = upload(token_b, project_id_a, "story.txt", "접근 불가 이야기".encode("utf-8"))

    assert r.status_code == 404, r.text
