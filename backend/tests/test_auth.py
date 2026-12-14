import os
import tempfile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

# Setup test database
TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_auth.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

engine = create_engine(
    f"sqlite:///{TEST_DB_PATH}",
    connect_args={"check_same_thread": False}
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.models import Base, ChildProfile
Base.metadata.create_all(bind=engine)

from app.main import app
from app.core.db import get_db

def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()

import pytest as _pytest


@_pytest.fixture(autouse=True)
def _use_module_db():
    prev = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    yield
    if prev is not None:
        app.dependency_overrides[get_db] = prev
    else:
        app.dependency_overrides.pop(get_db, None)

client = TestClient(app)

# Helper functions
def register_user(email, password="password123", display_name="Parent A"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": display_name,
            "consent_child_data": True
        }
    )

def login(email, password="password123"):
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password}
    )
    return response.json()["access_token"]

# Tests
def test_register_success():
    response = register_user("a@example.com")
    assert response.status_code == 201
    data = response.json()
    assert "id" in data
    assert data["email"] == "a@example.com"
    assert data["display_name"] == "Parent A"

def test_register_duplicate():
    email = "dup@example.com"
    response1 = register_user(email)
    assert response1.status_code == 201
    response2 = register_user(email)
    assert response2.status_code == 409

def test_register_consent_false():
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "no_consent@example.com",
            "password": "password123",
            "display_name": "No Consent",
            "consent_child_data": False
        }
    )
    assert response.status_code in (400, 422)

def test_login_success():
    email = "login_success@example.com"
    register_user(email)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "password123"}
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert data["scope"] == "parent_basic"

def test_login_wrong_password():
    email = "wrong_pw@example.com"
    register_user(email)
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "wrongpassword"}
    )
    assert response.status_code == 401

def test_me():
    email = "me@example.com"
    register_user(email)
    token = login(email)
    response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == email

def test_child_create_and_list():
    email = "child_test@example.com"
    register_user(email)
    token = login(email)

    # Create child
    response = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "nickname": "Kiddo",
            "birth_year_month": "2019-05-01"
        }
    )
    assert response.status_code == 201
    child_data = response.json()
    child_id = child_data["id"]

    # Verify ChildProfile exists
    db = TestingSessionLocal()
    try:
        profile = db.query(ChildProfile).filter(ChildProfile.child_id == child_id).first()
        assert profile is not None
    finally:
        db.close()

    # List children
    response = client.get(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1

def test_idor_other_users_child_404():
    # User A creates child
    email_a = "user_a@example.com"
    register_user(email_a)
    token_a = login(email_a)

    response = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "nickname": "Child A",
            "birth_year_month": "2019-05-01"
        }
    )
    child_id_a = response.json()["id"]

    # User B tries to access User A's child
    email_b = "user_b@example.com"
    register_user(email_b)
    token_b = login(email_b)

    response = client.get(
        f"/api/v1/children/{child_id_a}",
        headers={"Authorization": f"Bearer {token_b}"}
    )
    assert response.status_code == 404

def test_delete_requires_parent_full_and_pin_flow(monkeypatch):
    from app.core.config import get_settings
    # 이 테스트는 게이트 ON 사양(PIN 필수)을 검증한다 — 기본값은 게이트 OFF
    monkeypatch.setattr(get_settings(), "parent_gate_enabled", True)
    email = "pin_flow@example.com"
    register_user(email)
    token_basic = login(email)

    # Create child
    response = client.post(
        "/api/v1/children",
        headers={"Authorization": f"Bearer {token_basic}"},
        json={
            "nickname": "Kiddo",
            "birth_year_month": "2019-05-01"
        }
    )
    child_id = response.json()["id"]

    # DELETE with parent_basic token -> 403
    response = client.delete(
        f"/api/v1/children/{child_id}",
        headers={"Authorization": f"Bearer {token_basic}"}
    )
    assert response.status_code == 403

    # Verify PIN/verify without setting PIN -> 409
    response = client.post(
        "/api/v1/auth/pin/verify",
        headers={"Authorization": f"Bearer {token_basic}"},
        json={"pin": "1234"}
    )
    assert response.status_code == 409

    # POST /pin with PIN -> 204
    response = client.post(
        "/api/v1/auth/pin",
        headers={"Authorization": f"Bearer {token_basic}"},
        json={"pin": "1234"}
    )
    assert response.status_code == 204

    # Verify with wrong PIN -> 401
    response = client.post(
        "/api/v1/auth/pin/verify",
        headers={"Authorization": f"Bearer {token_basic}"},
        json={"pin": "9999"}
    )
    assert response.status_code == 401

    # Verify with correct PIN -> 200, scope parent_full
    response = client.post(
        "/api/v1/auth/pin/verify",
        headers={"Authorization": f"Bearer {token_basic}"},
        json={"pin": "1234"}
    )
    assert response.status_code == 200
    data = response.json()
    token_full = data["access_token"]
    assert data["scope"] == "parent_full"

    # DELETE with parent_full token -> 204
    response = client.delete(
        f"/api/v1/children/{child_id}",
        headers={"Authorization": f"Bearer {token_full}"}
    )
    assert response.status_code == 204

    # GET child -> 404
    response = client.get(
        f"/api/v1/children/{child_id}",
        headers={"Authorization": f"Bearer {token_full}"}
    )
    assert response.status_code == 404
