from datetime import datetime, timedelta, timezone
from passlib.context import CryptContext
from jose import jwt
from app.core.config import get_settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plain password against its hashed version."""
    return pwd_context.verify(plain, hashed)


def hash_pin(pin: str) -> str:
    """Hash a PIN using bcrypt."""
    return pwd_context.hash(pin)


def verify_pin(pin: str, hashed: str) -> bool:
    """Verify a plain PIN against its hashed version."""
    return pwd_context.verify(pin, hashed)


def create_access_token(
    subject: str, scope: str, expires_minutes: int, *, expires_at: datetime | None = None
) -> str:
    """JWT 액세스 토큰을 생성합니다.

    `expires_at`이 주어지면 그 값이 그대로 `exp`로 사용되고 `expires_minutes`는 무시됩니다.
    주어지지 않으면 기존처럼 `datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)`로
    만료 시각을 계산합니다. 기본 동작은 기존과 완전히 동일합니다.
    """
    settings = get_settings()
    exp = (
        expires_at
        if expires_at is not None
        else datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)
    )
    payload = {
        "sub": subject,
        "scope": scope,
        "exp": exp,
    }
    encoded_jwt = jwt.encode(
        payload, settings.jwt_secret, algorithm="HS256"
    )
    return encoded_jwt


def decode_token(token: str) -> dict:
    """Decode a JWT access token."""
    settings = get_settings()
    payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    return payload
