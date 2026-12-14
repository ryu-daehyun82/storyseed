from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Dict, Any

from app.core.db import get_db
from app.core.storage import get_storage
from app.core.logging import get_logger
from app.api.deps import require_parent_mode
from app.models import User, Child, VoiceNote, Artwork, Book
from app.services.privacy import delete_child_cascade

router = APIRouter(prefix="/api/v1/privacy", tags=["privacy"])
logger = get_logger(__name__)


def _get_owned_child(child_id: str, user: User, db: Session) -> Child:
    """Retrieve a child by ID, ensuring ownership and not soft-deleted.

    Args:
        child_id: Child ID.
        user: Parent user from JWT.
        db: Database session.

    Returns:
        Child instance.

    Raises:
        HTTPException: 404 if child not found or not owned by user.
    """
    child = db.query(Child).filter(
        Child.id == child_id,
        Child.user_id == user.id,
        Child.deleted_at.is_(None),
    ).first()

    if not child:
        raise HTTPException(status_code=404, detail="Child not found")

    return child


@router.delete("/children/{child_id}")
def delete_child(
    child_id: str,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
) -> Dict[str, int]:
    """Permanently erase a child and associated data (right-to-erasure).

    Args:
        child_id: Child ID to erase.
        user: Parent user from JWT (scope: parent_full).
        db: Database session.

    Returns:
        Summary of erasure: {"voice_purged": int, "artworks": int, "books": int}.
    """
    child = _get_owned_child(child_id, user, db)
    result = delete_child_cascade(db, get_storage(), child)

    logger.info(
        "child_erasure",
        extra={
            "child_id": child_id,
            **result,
        },
    )

    return result


@router.get("/children/{child_id}/data-summary")
def get_child_data_summary(
    child_id: str,
    user: User = Depends(require_parent_mode),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Get transparency summary of data held for a child.

    Args:
        child_id: Child ID.
        user: Parent user from JWT (scope: parent_full).
        db: Database session.

    Returns:
        Summary of artworks, voice notes, and books associated with child.
    """
    child = _get_owned_child(child_id, user, db)

    # Count artworks
    artworks_count = db.query(Artwork).filter(
        Artwork.child_id == child_id,
        Artwork.deleted_at.is_(None),
    ).count()

    # Count voice notes
    voice_notes_query = db.query(VoiceNote).filter(
        VoiceNote.child_id == child_id,
        VoiceNote.deleted_at.is_(None),
    )
    voice_total = voice_notes_query.count()
    voice_purged = voice_notes_query.filter(
        VoiceNote.original_purged_at.isnot(None)
    ).count()
    voice_retained = voice_total - voice_purged

    # Count books
    books_count = db.query(Book).filter(
        Book.child_id == child_id,
        Book.deleted_at.is_(None),
    ).count()

    return {
        "child_id": child_id,
        "nickname": child.nickname,
        "artworks": artworks_count,
        "voice_notes": {
            "total": voice_total,
            "original_purged": voice_purged,
            "original_retained": voice_retained,
        },
        "books": books_count,
    }
