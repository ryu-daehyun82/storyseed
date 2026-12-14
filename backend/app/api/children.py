from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.api.deps import get_current_user, require_parent_mode
from app.models import User, Child, ChildProfile
from app.schemas.children import (
    ChildCreate,
    ChildUpdate,
    ChildResponse,
    ProfileResponse,
    ProfileUpdate,
)

router = APIRouter(prefix="/api/v1/children", tags=["children"])


def _get_owned_child(child_id: str, user: User, db: Session) -> Child:
    """Helper to fetch a child owned by the current user, raising 404 if not found."""
    child = db.query(Child).filter(
        Child.id == child_id,
        Child.user_id == user.id,
        Child.deleted_at.is_(None),
    ).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    return child


@router.post("/", status_code=201, response_model=ChildResponse)
def create_child(
    body: ChildCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Child:
    """Create a new child profile."""
    child = Child(
        user_id=user.id,
        nickname=body.nickname,
        birth_year_month=body.birth_year_month,
        avatar_key=body.avatar_key,
        reading_level=body.reading_level if body.reading_level is not None else "auto",
    )
    db.add(child)
    db.flush()

    profile = ChildProfile(child_id=child.id)
    db.add(profile)
    db.commit()
    db.refresh(child)

    return child


@router.get("/", response_model=list[ChildResponse])
def list_children(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Child]:
    """List all children for the current user."""
    return db.query(Child).filter(
        Child.user_id == user.id,
        Child.deleted_at.is_(None),
    ).all()


@router.get("/{child_id}", response_model=ChildResponse)
def get_child(
    child_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Child:
    """Retrieve a specific child by ID."""
    return _get_owned_child(child_id, user, db)


@router.patch("/{child_id}", response_model=ChildResponse)
def update_child(
    child_id: str,
    body: ChildUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Child:
    """Update a child's information."""
    child = _get_owned_child(child_id, user, db)

    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(child, field, value)

    db.commit()
    db.refresh(child)

    return child


@router.delete("/{child_id}", status_code=204)
def delete_child(
    child_id: str,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
) -> Response:
    """Soft delete a child profile (parent_full scope required)."""
    child = _get_owned_child(child_id, user, db)

    child.deleted_at = datetime.now(timezone.utc)
    db.commit()

    return Response(status_code=204)


@router.get("/{child_id}/profile", response_model=ProfileResponse)
def get_child_profile(
    child_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChildProfile:
    """Retrieve a child's profile settings."""
    child = _get_owned_child(child_id, user, db)

    profile = db.query(ChildProfile).filter(
        ChildProfile.child_id == child.id
    ).first()

    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    return profile


@router.put("/{child_id}/profile", response_model=ProfileResponse)
def update_child_profile(
    child_id: str,
    body: ProfileUpdate,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
) -> ChildProfile:
    """Update a child's profile settings (parent_full scope required)."""
    child = _get_owned_child(child_id, user, db)

    profile = db.query(ChildProfile).filter(
        ChildProfile.child_id == child.id
    ).first()

    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)

    db.commit()
    db.refresh(profile)

    return profile
