import os
import tempfile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_parent_gate.db")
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


import pytest


@pytest.fixture(autouse=True)
def _use_module_db():
    prev = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev is not None:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)


client = TestClient(app)


def _register_and_login(email: str, password: str = "password123", display_name: str = "Parent") -> str:
    """회원가입 후 로그인하여 access_token 반환."""
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": display_name,
            "consent_child_data": True,
        },
    )
    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login_response.status_code == 200
    return login_response.json()["access_token"]


def _create_child(access_token: str, nickname: str = "Kiddo") -> str:
    """자녀 생성 후 id 반환."""
    response = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {access_token}"},
        json={
            "nickname": nickname,
            "birth_year_month": "2019-05-01",
        },
    )
    assert response.status_code in (200, 201)
    return response.json()["id"]


def _create_book_in_db(child_id, title: str, status: str = "published"):
    """DB에 직접 책 생성 (Project + Book)."""
    from app.models import Book, Project

    db = TestingSessionLocal()
    try:
        project = Project(child_id=child_id)
        db.add(project)
        db.flush()

        book = Book(
            project_id=project.id,
            child_id=child_id,
            title=title,
            cover_s3_key=f"derived/{child_id}/cover.png",
            page_count=1,
            status=status,
        )
        db.add(book)
        db.commit()
        return book.id
    finally:
        db.close()


def _enable_gate(monkeypatch):
    """부모 PIN 게이트를 켠다 (lru_cache 된 Settings 인스턴스 속성 패치)."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)


def test_parent_endpoint_open_when_gate_disabled():
    """게이트 비활성화(기본) 시 일반 로그인 토큰으로 부모 엔드포인트 접근 가능."""
    access_token = _register_and_login("gate_off_profile@example.com")
    child_id = _create_child(access_token)

    response = client.put(
        f"/api/v1/children/{child_id}/profile",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"safety_level": "strict"},
    )

    assert response.status_code == 200
    assert response.json()["safety_level"] == "strict"


def test_parent_endpoint_blocked_when_gate_enabled(monkeypatch):
    """게이트 활성화 시 일반 토큰은 403 (기존 PIN 사양)."""
    access_token = _register_and_login("gate_on_profile@example.com")
    child_id = _create_child(access_token)

    _enable_gate(monkeypatch)

    response = client.put(
        f"/api/v1/children/{child_id}/profile",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"safety_level": "strict"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Parent PIN verification required"


def test_child_delete_open_when_gate_disabled():
    """게이트 비활성화 시 일반 토큰으로 자녀 삭제 가능."""
    access_token = _register_and_login("gate_off_delete@example.com")
    child_id = _create_child(access_token)

    response = client.delete(
        f"/api/v1/children/{child_id}",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    assert response.status_code == 204


def test_parent_view_query_shows_unpublished_when_gate_disabled():
    """게이트 비활성화 시 parent_view=1 이면 미승인(review) 책도 보인다."""
    access_token = _register_and_login("gate_off_books@example.com")
    child_id = _create_child(access_token)

    _create_book_in_db(child_id, "Published Book", status="published")
    _create_book_in_db(child_id, "Review Book", status="review")

    response_without_flag = client.get(
        f"/api/v1/children/{child_id}/books",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response_without_flag.status_code == 200
    books_without_flag = response_without_flag.json()
    assert len(books_without_flag) == 1
    assert books_without_flag[0]["status"] == "published"

    response_with_flag = client.get(
        f"/api/v1/children/{child_id}/books",
        headers={"Authorization": f"Bearer {access_token}"},
        params={"parent_view": True},
    )
    assert response_with_flag.status_code == 200
    books_with_flag = response_with_flag.json()
    assert len(books_with_flag) == 2
    statuses = {book["status"] for book in books_with_flag}
    assert statuses == {"published", "review"}


def test_parent_view_query_ignored_when_gate_enabled(monkeypatch):
    """게이트 활성화 시 일반 토큰 + parent_view=1 이어도 published 만 보인다."""
    access_token = _register_and_login("gate_on_books@example.com")
    child_id = _create_child(access_token)

    _create_book_in_db(child_id, "Published Book", status="published")
    _create_book_in_db(child_id, "Review Book", status="review")

    _enable_gate(monkeypatch)

    response_with_flag = client.get(
        f"/api/v1/children/{child_id}/books",
        headers={"Authorization": f"Bearer {access_token}"},
        params={"parent_view": True},
    )
    assert response_with_flag.status_code == 200
    books = response_with_flag.json()
    assert len(books) == 1
    assert books[0]["status"] == "published"
