from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import (
    hash_password,
    verify_password,
    hash_pin,
    verify_pin,
    create_access_token,
)
from app.api.deps import get_current_user
from app.models import User
from app.schemas.auth import (
    RegisterRequest,
    LoginRequest,
    PinRequest,
    UserResponse,
    TokenResponse,
    SignupRequest,
    SignupResponse,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/register", status_code=201, response_model=UserResponse)
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    if not body.consent_child_data:
        raise HTTPException(status_code=400, detail="consent_child_data is required")

    email = body.email.lower()

    existing_user = db.query(User).filter(User.email == email).first()
    if existing_user:
        raise HTTPException(status_code=409, detail="Email already registered")

    user = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        auth_provider="email",
        consent_child_data_at=datetime.now(timezone.utc),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/signup", status_code=201, response_model=SignupResponse)
def signup(body: SignupRequest, db: Session = Depends(get_db)):
    email = body.email.lower()
    username = body.username.lower()

    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=409, detail="이미 가입된 이메일이에요")

    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=409, detail="이미 사용 중인 아이디예요")

    now = datetime.now(timezone.utc)
    user = User(
        email=email,
        username=username,
        phone=body.phone,
        password_hash=hash_password(body.password),
        display_name=body.name,
        auth_provider="email",
        consent_child_data_at=now if body.consent_child_data else None,
        consent_marketing=body.consent_marketing,
        last_login_at=now,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return SignupResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        username=user.username,
        phone=user.phone,
        access_token=create_access_token(str(user.id), "parent_basic", 60),
        scope="parent_basic",
    )


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)):
    identifier = body.email.strip().lower()
    if "@" in identifier:
        user = db.query(User).filter(
            User.email == identifier,
            User.deleted_at.is_(None)
        ).first()
    else:
        user = db.query(User).filter(
            User.username == identifier,
            User.deleted_at.is_(None)
        ).first()

    if not user or not user.password_hash or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    user.last_login_at = datetime.now(timezone.utc)
    db.commit()

    return TokenResponse(
        access_token=create_access_token(str(user.id), "parent_basic", 60),
        scope="parent_basic"
    )


@router.post("/pin", status_code=204)
def set_pin(body: PinRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.pin_hash = hash_pin(body.pin)
    db.add(user)
    db.commit()
    return Response(status_code=204)


@router.post("/pin/verify", response_model=TokenResponse)
def verify_pin_endpoint(body: PinRequest, user: User = Depends(get_current_user)):
    if not user.pin_hash:
        raise HTTPException(status_code=409, detail="PIN not set")

    if not verify_pin(body.pin, user.pin_hash):
        raise HTTPException(status_code=401, detail="Invalid PIN")

    return TokenResponse(
        access_token=create_access_token(str(user.id), "parent_full", 15),
        scope="parent_full"
    )


@router.get("/me", response_model=UserResponse)
def get_me(user: User = Depends(get_current_user)):
    return user

@router.post("/demo", response_model=TokenResponse)
def demo_login(db: Session = Depends(get_db)):
    """원클릭 데모 로그인 (dev 환경 전용)"""
    from app.core.config import get_settings
    settings = get_settings()
    if settings.app_env != "dev":
        raise HTTPException(status_code=404, detail="Not Found")

    from datetime import date
    from app.models import Child, ChildProfile

    email = "demo@storyseed.dev"
    user = db.query(User).filter(User.email == email).first()
    now = datetime.now(timezone.utc)

    if not user:
        user = User(
            email=email,
            display_name="데모 부모",
            auth_provider="demo",
            consent_child_data_at=now,
            password_hash=None,
        )
        db.add(user)
        db.flush()

    if user.pin_hash is None:
        user.pin_hash = hash_pin("1234")

    child = db.query(Child).filter(Child.user_id == user.id).first()
    if not child:
        child = Child(
            user_id=user.id,
            nickname="새싹이",
            birth_year_month=date(2020, 1, 1),
        )
        db.add(child)
        db.flush()
        db.add(ChildProfile(child_id=child.id))

    user.last_login_at = now
    db.commit()

    return TokenResponse(
        access_token=create_access_token(user.id, "parent_basic", 60),
        scope="parent_basic",
    )
