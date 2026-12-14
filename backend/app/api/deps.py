from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import decode_token
from app.models import User
from sqlalchemy.orm import Session

bearer_scheme = HTTPBearer(auto_error=False)


def get_token_payload(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = decode_token(credentials.credentials)
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return payload


def get_current_user(
    payload: dict = Depends(get_token_payload),
    db: Session = Depends(get_db),
) -> User:
    user = db.query(User).filter(
        User.id == payload.get("sub"),
        User.deleted_at.is_(None)
    ).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid token subject")
    return user


def parent_gate_enabled() -> bool:
    """부모 PIN 게이트 활성 여부 (설정은 런타임에 읽어 테스트 monkeypatch를 허용)."""
    return get_settings().parent_gate_enabled


def is_parent_view(payload: dict, parent_view: bool = False) -> bool:
    """부모 시점 조회 허용 여부. 게이트가 꺼져 있으면 명시적 parent_view 요청을 신뢰한다."""
    if payload.get("scope") == "parent_full":
        return True
    return parent_view and not parent_gate_enabled()


def require_parent_mode(
    payload: dict = Depends(get_token_payload),
    user: User = Depends(get_current_user),
) -> User:
    """게이트가 꺼져 있으면 로그인 사용자를 부모로 간주, 켜져 있으면 parent_full 스코프를 요구한다."""
    if parent_gate_enabled() and payload.get("scope") != "parent_full":
        raise HTTPException(status_code=403, detail="Parent PIN verification required")
    return user
