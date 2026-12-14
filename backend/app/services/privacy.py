from datetime import datetime, timedelta, timezone
from sqlalchemy import select
from app.models import VoiceNote, Artwork, Book, SafetyLog, ChildLanguageSnapshot
from app.core.storage import Storage, ImmutableKeyError


class PIILeakError(Exception):
    """Raised when personally identifiable information is detected in a payload before external transmission."""
    pass


def mask_child_refs(text: str, child_nickname: str, alias: str = "아이") -> tuple[str, dict]:
    """
    Replace all occurrences of child_nickname with alias in text.
    Used right before sending text to external AI providers so the child's real nickname never leaves (설계서 ③ §18).

    Args:
        text: Input text potentially containing child nickname
        child_nickname: The nickname to mask
        alias: Replacement alias (default: "아이")

    Returns:
        tuple[str, dict]: (masked_text, {alias: child_nickname})
        If child_nickname is empty/blank, returns (text, {})
    """
    if not child_nickname or not child_nickname.strip():
        return (text, {})

    masked_text = text.replace(child_nickname, alias)
    mapping = {alias: child_nickname}
    return (masked_text, mapping)


def unmask(text: str, mapping: dict) -> str:
    """
    Reverse masking by replacing aliases back to original values.

    Args:
        text: Masked text
        mapping: Dictionary of {alias: original}

    Returns:
        str: Unmasked text
    """
    unmasked = text
    for alias, original in mapping.items():
        unmasked = unmasked.replace(alias, original)
    return unmasked


def assert_no_pii(payload: str, forbidden: list[str]) -> None:
    """
    Verify payload contains none of the forbidden strings (case-insensitive).
    Final gate right before external transmission.

    Args:
        payload: Text to check
        forbidden: List of forbidden strings

    Raises:
        PIILeakError: If any non-empty forbidden string found in payload
    """
    payload_lower = payload.lower()
    for forbidden_str in forbidden:
        if forbidden_str and forbidden_str.strip() and forbidden_str.lower() in payload_lower:
            raise PIILeakError(f"PII detected: '{forbidden_str}' found in payload")


def purge_expired_voice_originals(
    db,
    storage: Storage,
    *,
    retention_days: int = 90,
    now: datetime | None = None,
    dry_run: bool = False
) -> int:
    """
    Purge voice note originals older than retention_days (설계서 ② §12: 음성 원본 90일 파기).

    Args:
        db: SQLAlchemy session
        storage: Storage instance for S3 operations
        retention_days: Number of days to retain (default 90)
        now: Current datetime (default: now in UTC)
        dry_run: If True, count only without deleting

    Returns:
        int: Number of voice notes purged
    """
    if now is None:
        now = datetime.now(timezone.utc)

    cutoff = now - timedelta(days=retention_days)

    # Query voice notes eligible for purge
    stmt = select(VoiceNote).where(
        VoiceNote.original_purged_at.is_(None),
        VoiceNote.created_at < cutoff
    )
    notes = db.execute(stmt).scalars().all()

    if dry_run:
        return len(notes)

    count = 0
    for note in notes:
        storage.purge_original(note.s3_key_original)
        note.original_purged_at = now
        db.add(
            SafetyLog(
                child_id=note.child_id,
                stage="input_voice",
                rule="retention_purge",
                severity="info",
                action="purged",
                evidence={"voice_note_id": note.id, "s3_key": note.s3_key_original}
            )
        )
        count += 1

    db.commit()
    return count


def delete_child_cascade(db, storage: Storage, child) -> dict:
    """
    Right-to-erasure: soft-delete child and cascade purge all associated data.

    Args:
        db: SQLAlchemy session
        storage: Storage instance for S3 operations
        child: Child instance to erase

    Returns:
        dict: {"voice_purged": count, "artworks": count, "books": count}
    """
    now = datetime.now(timezone.utc)

    # Soft-delete child
    child.deleted_at = now

    # Voice notes: purge originals and delete
    voice_purged = 0
    stmt_voice = select(VoiceNote).where(VoiceNote.child_id == child.id)
    voice_notes = db.execute(stmt_voice).scalars().all()

    for note in voice_notes:
        if note.original_purged_at is None:
            storage.purge_original(note.s3_key_original)
            note.original_purged_at = now
            voice_purged += 1
            db.add(
                SafetyLog(
                    child_id=note.child_id,
                    stage="input_voice",
                    rule="erasure_purge",
                    severity="info",
                    action="purged",
                    evidence={"voice_note_id": note.id}
                )
            )
        note.deleted_at = now

    # 언어 스냅샷: 파생 분석도 남기지 않는다(하드 삭제). 원문은 위에서 이미 처리됨.
    snapshots_deleted = (
        db.query(ChildLanguageSnapshot)
        .filter(ChildLanguageSnapshot.child_id == child.id)
        .delete(synchronize_session=False)
    )

    # Artworks
    artworks_count = 0
    stmt_art = select(Artwork).where(
        Artwork.child_id == child.id,
        Artwork.deleted_at.is_(None)
    )
    artworks = db.execute(stmt_art).scalars().all()
    for artwork in artworks:
        artwork.deleted_at = now
        artworks_count += 1

    # Books
    books_count = 0
    stmt_book = select(Book).where(
        Book.child_id == child.id,
        Book.deleted_at.is_(None)
    )
    books = db.execute(stmt_book).scalars().all()
    for book in books:
        book.deleted_at = now
        books_count += 1

    # Derived S3 objects (thumbs, normalized) are cleaned by bucket lifecycle policy, not here
    db.commit()

    return {
        "voice_purged": voice_purged,
        "artworks": artworks_count,
        "books": books_count,
        "language_snapshots": snapshots_deleted,
    }
