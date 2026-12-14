import os
import tempfile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "storyseed_test_signup.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

engine = create_engine(
    f"sqlite:///{TEST_DB_PATH}",
    connect_args={"check_same_thread": False}
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

from app.models import Base, User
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


def signup_payload(**overrides):
    base = {
        "name": "테스터",
        "phone": "010-1234-5678",
        "email": "tester1@example.com",
        "username": "tester1",
        "password": "password123",
        "password_confirm": "password123",
        "consent_child_data": True,
        "consent_marketing": False,
    }
    base.update(overrides)
    return base


def do_signup(**overrides):
    return client.post("/api/v1/auth/signup", json=signup_payload(**overrides))


def test_signup_success():
    resp = do_signup(email="success@example.com", username="success_user")
    assert resp.status_code == 201
    data = resp.json()
    assert "access_token" in data
    assert data["username"] == "success_user"
    assert data["display_name"] == "테스터"
    assert data["phone"] == "010-1234-5678"
    assert data["email"] == "success@example.com"

    token = data["access_token"]
    me_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "success@example.com"


def test_signup_password_mismatch():
    resp = do_signup(
        email="mismatch@example.com",
        username="mismatch_user",
        password="password123",
        password_confirm="password456",
    )
    assert resp.status_code == 422


def test_signup_duplicate_email():
    resp1 = do_signup(email="duplicate@example.com", username="dup_user1")
    assert resp1.status_code == 201

    resp2 = do_signup(email="duplicate@example.com", username="dup_user2")
    assert resp2.status_code == 409


def test_signup_duplicate_username():
    resp1 = do_signup(email="user1@example.com", username="duplicateuser")
    assert resp1.status_code == 201

    resp2 = do_signup(email="user2@example.com", username="duplicateuser")
    assert resp2.status_code == 409


def test_signup_invalid_username():
    for idx, invalid_username in enumerate(["TesterUp", "테스터", "abc"]):
        resp = do_signup(
            email=f"invaliduser{idx}@example.com",
            username=invalid_username,
        )
        assert resp.status_code == 422


def test_signup_invalid_phone():
    resp = do_signup(email="phone@example.com", username="phone_user", phone="010abc!!")
    assert resp.status_code == 422


def test_login_with_username_and_email():
    signup_resp = do_signup(email="login@example.com", username="login_user")
    assert signup_resp.status_code == 201

    login_resp_username = client.post(
        "/api/v1/auth/login",
        json={"email": "login_user", "password": "password123"}
    )
    assert login_resp_username.status_code == 200
    assert "access_token" in login_resp_username.json()

    login_resp_email = client.post(
        "/api/v1/auth/login",
        json={"email": "login@example.com", "password": "password123"}
    )
    assert login_resp_email.status_code == 200
    assert "access_token" in login_resp_email.json()


def test_signup_short_password():
    resp = do_signup(
        email="shortpass@example.com",
        username="shortpass_user",
        password="abc1234",
        password_confirm="abc1234",
    )
    assert resp.status_code == 422


def test_signup_consent_required():
    resp = do_signup(
        email="nonconsent@example.com",
        username="nonconsent_user",
        consent_child_data=False,
    )
    assert resp.status_code == 422


def test_signup_consent_marketing_stored():
    resp = do_signup(
        email="marketing@example.com",
        username="marketing_user",
        consent_marketing=True,
    )
    assert resp.status_code == 201

    db = TestingSessionLocal()
    try:
        user = db.query(User).filter(User.email == "marketing@example.com").first()
        assert user is not None
        assert user.consent_marketing is True
        assert user.consent_child_data_at is not None
    finally:
        db.close()
