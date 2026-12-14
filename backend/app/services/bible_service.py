"""Bible service module.

Canonical description contract:
  canonical_desc = {
    "immutable": {...species, color, visual traits...},
    "mutable": {...personality, likes, friends, recent_events...}
  }

Enforced at service layer:
  - immutable: written once at creation, never modified
  - mutable: can be patched via merge operations
"""

import logging

from sqlalchemy.orm import Session
from app.engines.name_guard import is_generic_name
from app.models import StoryBible, StoryBibleSnapshot, Character

logger = logging.getLogger(__name__)


class BibleServiceError(Exception):
    """Base exception for bible service errors."""
    pass


class DuplicateCharacterError(BibleServiceError):
    """Raised when attempting to create a character that already exists."""
    pass


class ImmutableViolationError(BibleServiceError):
    """Raised when attempting to modify immutable fields."""
    pass


class RefImageLimitError(BibleServiceError):
    """Raised when the reference-image limit for a character is exceeded."""
    pass


MAX_REF_IMAGES = 5

# 캐릭터 출처(origin) — 어디서 이름이 왔는지 기록한다.
ORIGIN_SPEECH = "speech"      # 아이가 직접 말한 이름
ORIGIN_VISION = "vision"      # 그림 분석(비전 모델)이 라벨에서 추측한 이름
ORIGIN_MANUAL = "manual"      # 부모가 직접 등록
ORIGIN_PRESET = "preset"      # 기본 제공 캐릭터
ORIGIN_LEGACY = "legacy"      # origin 도입 이전에 등록된 행

# 자동 파이프라인이 Bible에 등록해도 되는 출처.
# vision은 제외한다 — 비전 모델 라벨 추측이 캐스트를 오염시킨 원인.
AUTO_REGISTERABLE_ORIGINS = frozenset({ORIGIN_SPEECH, ORIGIN_MANUAL, ORIGIN_PRESET})


def is_registerable_origin(origin: str | None) -> bool:
    """자동 파이프라인이 이 출처의 캐릭터를 Bible에 등록해도 되는지 판정한다."""
    if not origin:
        return True
    return origin in AUTO_REGISTERABLE_ORIGINS


def get_or_create_bible(db: Session, child_id: str) -> StoryBible:
    """Get existing bible or create new one.

    Args:
        db: SQLAlchemy session
        child_id: Child identifier

    Returns:
        StoryBible instance
    """
    bible = db.query(StoryBible).filter(StoryBible.child_id == child_id).first()
    if bible:
        return bible

    bible = StoryBible(
        child_id=child_id,
        version=1,
        style_profile={},
        tone_profile={}
    )
    db.add(bible)
    db.commit()
    db.refresh(bible)
    return bible


def create_character(
    db: Session,
    bible: StoryBible,
    name: str,
    kind: str | None,
    immutable: dict,
    mutable: dict,
    source_artwork_id: str | None = None,
    origin: str = ORIGIN_MANUAL
) -> Character:
    """Create a new character in the bible.

    Args:
        db: SQLAlchemy session
        bible: Parent StoryBible
        name: Character name
        kind: Character kind (optional)
        immutable: Immutable traits dict
        mutable: Mutable traits dict
        source_artwork_id: Source artwork reference (optional)
        origin: 이름의 출처 (speech/vision/manual/preset)

    Returns:
        Created Character instance

    Raises:
        DuplicateCharacterError: If active character with same name exists
    """
    existing = db.query(Character).filter(
        Character.story_bible_id == bible.id,
        Character.name == name,
        Character.status == "active"
    ).first()

    if existing:
        raise DuplicateCharacterError(f"Active character '{name}' already exists")

    canonical_desc = {
        "immutable": dict(immutable or {}),
        "mutable": dict(mutable or {})
    }

    character = Character(
        story_bible_id=bible.id,
        name=name,
        kind=kind,
        canonical_desc=canonical_desc,
        source_artwork_id=source_artwork_id,
        status="active",
        origin=origin
    )
    db.add(character)
    db.commit()
    db.refresh(character)
    return character


def update_character_mutable(db: Session, character: Character, mutable_patch: dict) -> Character:
    """Update mutable fields of a character.

    Args:
        db: SQLAlchemy session
        character: Character to update
        mutable_patch: Dict of mutable fields to merge

    Returns:
        Updated Character instance

    Raises:
        ImmutableViolationError: If attempting to modify immutable fields
    """
    immutable_fields = character.canonical_desc.get("immutable", {})
    overlap = set(mutable_patch.keys()) & set(immutable_fields.keys())

    if overlap:
        raise ImmutableViolationError(
            f"Cannot modify immutable field(s): {sorted(overlap)}"
        )

    existing_mutable = character.canonical_desc.get("mutable", {})
    new_desc = {
        "immutable": dict(immutable_fields),
        "mutable": {**existing_mutable, **mutable_patch}
    }
    character.canonical_desc = new_desc
    db.commit()
    db.refresh(character)
    return character


def snapshot_bible(db: Session, bible: StoryBible) -> StoryBibleSnapshot:
    """Create a snapshot of the current bible state.

    Args:
        db: SQLAlchemy session
        bible: StoryBible to snapshot

    Returns:
        Created StoryBibleSnapshot instance
    """
    active_characters = db.query(Character).filter(
        Character.story_bible_id == bible.id,
        Character.status == "active"
    ).all()

    characters_data = []
    for char in active_characters:
        canonical = char.canonical_desc or {}
        characters_data.append({
            "name": char.name,
            "kind": char.kind,
            "status": char.status,
            "immutable": canonical.get("immutable", {}),
            "mutable": canonical.get("mutable", {}),
            "origin": char.origin or ORIGIN_LEGACY
        })

    snapshot = {
        "version": bible.version,
        "style_profile": bible.style_profile or {},
        "tone_profile": bible.tone_profile or {},
        "characters": characters_data
    }

    snap_obj = StoryBibleSnapshot(
        story_bible_id=bible.id,
        version=bible.version,
        snapshot=snapshot
    )
    db.add(snap_obj)

    bible.version = bible.version + 1
    db.commit()
    db.refresh(snap_obj)
    db.refresh(bible)
    return snap_obj


def load_bible_context(db: Session, child_id: str) -> dict:
    """Load bible context for a child.

    Args:
        db: SQLAlchemy session
        child_id: Child identifier

    Returns:
        Dict with style_profile, tone_profile, and characters
    """
    bible = db.query(StoryBible).filter(StoryBible.child_id == child_id).first()

    if not bible:
        return {
            "style_profile": {},
            "tone_profile": {},
            "characters": []
        }

    active_characters = db.query(Character).filter(
        Character.story_bible_id == bible.id,
        Character.status == "active"
    ).all()

    characters_data = []
    for char in active_characters:
        canonical = char.canonical_desc or {}
        characters_data.append({
            "name": char.name,
            "kind": char.kind,
            "immutable": canonical.get("immutable", {}),
            "mutable": canonical.get("mutable", {}),
            "origin": char.origin or ORIGIN_LEGACY
        })

    return {
        "style_profile": bible.style_profile or {},
        "tone_profile": bible.tone_profile or {},
        "characters": characters_data
    }


def inherit_for_new_book(db: Session, project) -> dict:
    """Inherit bible context for a new book.

    If the project belongs to a series, load the bible snapshot that the
    latest book of the series was built with ("book 2 starts from the bible
    as of book 1"). Falls back to the live bible context otherwise.

    Args:
        db: SQLAlchemy session
        project: Project instance

    Returns:
        Dict with inherited style_profile, tone_profile, and characters
    """
    from app.models import Book

    if project.series_id is None:
        return load_bible_context(db, project.child_id)

    latest_book = db.query(Book).filter(
        Book.series_id == project.series_id,
        Book.bible_snapshot_version.isnot(None)
    ).order_by(Book.series_no.desc()).first()

    if not latest_book:
        return load_bible_context(db, project.child_id)

    bible = db.query(StoryBible).filter(StoryBible.child_id == project.child_id).first()
    if not bible:
        return load_bible_context(db, project.child_id)

    snap = db.query(StoryBibleSnapshot).filter(
        StoryBibleSnapshot.story_bible_id == bible.id,
        StoryBibleSnapshot.version == latest_book.bible_snapshot_version
    ).first()

    if snap:
        snap_data = snap.snapshot or {}
        return {
            "style_profile": snap_data.get("style_profile", {}),
            "tone_profile": snap_data.get("tone_profile", {}),
            "characters": snap_data.get("characters", [])
        }

    return load_bible_context(db, project.child_id)


def apply_book_updates(db: Session, bible: StoryBible, updates: list[dict]) -> StoryBibleSnapshot:
    """Apply character updates to a bible and snapshot.

    Args:
        db: SQLAlchemy session
        bible: StoryBible to update
        updates: List of {"name": str, "mutable_patch": dict} dicts

    Returns:
        New StoryBibleSnapshot
    """
    for update in updates:
        name = update.get("name")
        mutable_patch = update.get("mutable_patch", {})

        character = db.query(Character).filter(
            Character.story_bible_id == bible.id,
            Character.name == name,
            Character.status == "active"
        ).first()

        if character:
            update_character_mutable(db, character, mutable_patch)

    return snapshot_bible(db, bible)


def _normalize_name(name: str) -> str:
    """Return a case-insensitive, whitespace-insensitive key for a name."""
    return "".join(str(name or "").split()).casefold()


def update_character_canon(
    db: Session,
    character: Character,
    *,
    immutable_patch: dict | None = None,
    mutable_patch: dict | None = None,
    name: str | None = None,
    kind: str | None = None,
) -> Character:
    """Parent-mode canonical edit: partial merge, never a full overwrite.

    Unlike :func:`update_character_mutable`, this DOES allow immutable edits
    (parent mode only). Because immutable traits drive story/illustration
    consistency, callers should snapshot the bible first for auditability.

    Args:
        db: SQLAlchemy session
        character: Character to update
        immutable_patch: Partial dict merged into the immutable section (empty/None ignored)
        mutable_patch: Partial dict merged into the mutable section (empty/None ignored)
        name: New display name (stripped) when provided and non-blank
        kind: New kind when provided

    Returns:
        Updated Character instance
    """
    current = character.canonical_desc or {}
    new_immutable = dict(current.get("immutable", {}))
    new_mutable = dict(current.get("mutable", {}))

    if immutable_patch:
        new_immutable.update(immutable_patch)
    if mutable_patch:
        new_mutable.update(mutable_patch)

    # Reassign a brand-new dict: in-place mutation of JSON columns is not tracked.
    character.canonical_desc = {"immutable": new_immutable, "mutable": new_mutable}

    if name is not None and name.strip():
        character.name = name.strip()
    if kind is not None:
        character.kind = kind

    db.commit()
    db.refresh(character)
    return character


def find_character_by_name(db: Session, bible: StoryBible, name: str) -> Character | None:
    """Find an active character by name, ignoring case and whitespace.

    Used by downstream pipelines to decide whether a name appearing in a story
    refers to an already-known character.

    Args:
        db: SQLAlchemy session
        bible: Parent StoryBible
        name: Name to match

    Returns:
        Matching active Character or None
    """
    if not name or not str(name).strip():
        return None

    target = _normalize_name(name)
    candidates = db.query(Character).filter(
        Character.story_bible_id == bible.id,
        Character.status == "active"
    ).all()

    for char in candidates:
        if _normalize_name(char.name) == target:
            return char
    return None


def is_registerable_name(name: str, species: str | None = None) -> bool:
    """자동 파이프라인이 만든 이름을 Bible에 등록해도 되는 고유명사인지 판정한다.

    보통명사·부사·대명사(함께/친구/인형 …)이거나 종(species)과 같은 이름이면 False.
    아이가 직접 지은 새 이름(토토·핑핑·삐용 …)은 목록에 없으므로 True로 통과한다.
    """
    return not is_generic_name(name, species)


def register_new_characters(
    db: Session,
    bible: StoryBible,
    candidates: list[dict],
    origin: str = ORIGIN_SPEECH
) -> list[Character]:
    """Idempotently register StoryDraft `new_canon_candidates`.

    PUBLISH 단계에서 호출 예정 (handlers.py 배선은 별도 작업).

    Names that already exist (case/whitespace-insensitive) are skipped, as are
    duplicates within the same batch and blank names.

    Args:
        db: SQLAlchemy session
        bible: Parent StoryBible
        candidates: List of {"name": str, "kind": str|None, "immutable": dict, "mutable": dict}
        origin: 후보들의 출처. vision이면 캐스트에 자동 등록하지 않는다.

    Returns:
        List of the Character instances that were newly created
    """
    if not is_registerable_origin(origin):
        logger.info(
            "출처 '%s' 후보는 캐스트에 자동 등록하지 않는다 (%d건 생략)",
            origin, len(candidates or [])
        )
        return []

    created: list[Character] = []
    seen: set[str] = set()

    for candidate in candidates or []:
        name = str(candidate.get("name") or "").strip()
        if not name:
            continue

        # 보통명사·부사가 고유명사로 등록되는 것을 막는다(이름 없는 등장인물로 남김)
        immutable = candidate.get("immutable")
        species = immutable.get("species") if isinstance(immutable, dict) else None
        if not is_registerable_name(name, species):
            logger.warning(
                "보통명사 이름 '%s'(species=%s) — Bible 등록 생략", name, species or "unknown"
            )
            continue

        norm = _normalize_name(name)
        if norm in seen:
            continue
        seen.add(norm)

        if find_character_by_name(db, bible, name) is not None:
            continue

        try:
            char = create_character(
                db,
                bible,
                name=name,
                kind=candidate.get("kind"),
                immutable=candidate.get("immutable") or {},
                mutable=candidate.get("mutable") or {},
                origin=origin
            )
        except DuplicateCharacterError:
            continue
        created.append(char)

    return created


def add_ref_image_key(
    db: Session,
    character: Character,
    key: str,
    max_images: int = MAX_REF_IMAGES
) -> Character:
    """Append a reference image storage key to a character.

    Args:
        db: SQLAlchemy session
        character: Character to update
        key: Storage key to append
        max_images: Maximum number of reference images allowed

    Returns:
        Updated Character instance

    Raises:
        RefImageLimitError: If the character already holds `max_images` keys
    """
    keys = list(character.ref_image_s3_keys or [])
    if len(keys) >= max_images:
        raise RefImageLimitError(f"reference image limit reached ({max_images})")

    if key not in keys:
        keys.append(key)

    # Reassign a new list: in-place append on a JSON column is not change-tracked.
    character.ref_image_s3_keys = keys
    db.commit()
    db.refresh(character)
    return character


def remove_ref_image_key(db: Session, character: Character, index: int) -> Character:
    """Remove a reference image key by index.

    The stored object itself is intentionally left in place; deletion is
    delegated to the storage lifecycle / retention job.

    Args:
        db: SQLAlchemy session
        character: Character to update
        index: Zero-based index of the key to remove

    Returns:
        Updated Character instance

    Raises:
        IndexError: If index is out of range
    """
    keys = list(character.ref_image_s3_keys or [])
    if index < 0 or index >= len(keys):
        raise IndexError("reference image index out of range")

    keys.pop(index)
    character.ref_image_s3_keys = keys  # new list, not in-place
    db.commit()
    db.refresh(character)
    return character


def next_ref_image_index(character: Character) -> int:
    """Return the next free `ref_<n>` index for a character.

    Never returns an index that collides with an existing key (relevant after
    a middle image has been deleted).

    Args:
        character: Character whose keys are inspected

    Returns:
        Next available integer index
    """
    keys = character.ref_image_s3_keys or []
    max_idx = -1
    for key in keys:
        try:
            idx_part = str(key).split("ref_")[-1].split(".")[0]
            idx = int(idx_part)
        except (IndexError, ValueError):
            continue
        if idx > max_idx:
            max_idx = idx

    return max_idx + 1 if max_idx >= 0 else len(keys)


def count_books_featuring(db: Session, child_id: str, name: str) -> int:
    """Heuristically count how many books a character appears in.

    TODO: replace this text-match heuristic with a proper `book_characters`
    association table once the publish pipeline records character usage.

    Args:
        db: SQLAlchemy session
        child_id: Child identifier
        name: Character name to look for

    Returns:
        Number of non-deleted books whose story text mentions the name (0 on failure)
    """
    if not name or not str(name).strip():
        return 0

    from app.models import Book, Story

    try:
        return (
            db.query(Book)
            .join(Story, Story.project_id == Book.project_id)
            .filter(
                Book.child_id == child_id,
                Book.deleted_at.is_(None),
                Story.full_text.like(f"%{name}%")
            )
            .count()
        )
    except Exception:
        return 0
