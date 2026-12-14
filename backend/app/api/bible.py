from fastapi import APIRouter, Depends, HTTPException, File, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.storage import get_storage, media_url
from app.api.deps import get_current_user, require_parent_mode
from app.models import User, Child, Character, StoryBible
from app.services import bible_service
from app.services.media import MAX_IMAGE_BYTES, InvalidImageError, strip_exif_and_normalize
from app.schemas.bible import (
    CharacterCreate,
    CharacterResponse,
    CharacterMutableUpdate,
    CharacterCanonUpdate,
    CharacterCanonResponse,
    CharacterImagesResponse,
    ReusableCharacter,
    ReusableCharacterList,
    BibleResponse,
)

router = APIRouter(prefix="/api/v1/children/{child_id}/bible", tags=["bible"])
characters_router = APIRouter(prefix="/api/v1/children/{child_id}/characters", tags=["characters"])


def _get_owned_child(child_id: str, user: User, db: Session) -> Child:
    """Retrieve child by id, ensuring ownership and non-deleted status."""
    child = db.query(Child).filter(Child.id == child_id, Child.user_id == user.id, Child.deleted_at.is_(None)).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    return child


def _ref_image_urls(char: Character) -> list[str]:
    """Presigned URLs for a character's reference images (best-effort)."""
    keys = char.ref_image_s3_keys or []
    if not keys:
        return []
    try:
        return [media_url(k) for k in keys]
    except Exception:
        # Storage unavailable must not break bible reads.
        return []


def _character_to_response(char: Character) -> CharacterResponse:
    """Convert Character model to CharacterResponse schema."""
    desc = char.canonical_desc or {}
    return CharacterResponse(
        id=char.id,
        name=char.name,
        kind=char.kind,
        immutable=desc.get("immutable", {}),
        mutable=desc.get("mutable", {}),
        status=char.status or "active",
        origin=char.origin or bible_service.ORIGIN_LEGACY,
        ref_image_urls=_ref_image_urls(char)
    )


def _get_bible_character(character_id: str, child_id: str, user: User, db: Session) -> Character:
    """Retrieve character ensuring ownership and existence."""
    child = _get_owned_child(child_id, user, db)
    bible = db.query(StoryBible).filter(StoryBible.child_id == child.id).first()
    if not bible:
        raise HTTPException(status_code=404, detail="Character not found")
    char = db.query(Character).filter(Character.id == character_id, Character.story_bible_id == bible.id).first()
    if not char:
        raise HTTPException(status_code=404, detail="Character not found")
    return char


@router.get("/", response_model=BibleResponse)
def get_bible(child_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> BibleResponse:
    """Retrieve child's story bible and active characters."""
    child = _get_owned_child(child_id, user, db)
    bible = bible_service.get_or_create_bible(db, child.id)
    characters = db.query(Character).filter(Character.story_bible_id == bible.id, Character.status == "active").all()
    return BibleResponse(
        child_id=child.id,
        version=bible.version,
        style_profile=bible.style_profile or {},
        tone_profile=bible.tone_profile or {},
        characters=[_character_to_response(c) for c in characters]
    )


@router.post("/characters", status_code=201, response_model=CharacterResponse)
def create_character(child_id: str, body: CharacterCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CharacterResponse:
    """Create a new character in the story bible."""
    child = _get_owned_child(child_id, user, db)
    bible = bible_service.get_or_create_bible(db, child.id)
    try:
        char = bible_service.create_character(
            db,
            bible,
            name=body.name,
            kind=body.kind,
            immutable=body.immutable,
            mutable=body.mutable,
            origin=bible_service.ORIGIN_MANUAL
        )
    except bible_service.DuplicateCharacterError:
        raise HTTPException(status_code=409, detail="Character name already exists")
    return _character_to_response(char)


@router.patch("/characters/{character_id}", response_model=CharacterResponse)
def update_character(child_id: str, character_id: str, body: CharacterMutableUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CharacterResponse:
    """Update character mutable fields."""
    char = _get_bible_character(character_id, child_id, user, db)
    try:
        bible_service.update_character_mutable(db, char, body.mutable)
    except bible_service.ImmutableViolationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _character_to_response(char)


@router.delete("/characters/{character_id}", status_code=204)
def delete_character(child_id: str, character_id: str, user: User = Depends(require_parent_mode), db: Session = Depends(get_db)) -> Response:
    """Soft-retire a character from the story bible."""
    char = _get_bible_character(character_id, child_id, user, db)
    char.status = "retired"
    db.commit()
    return Response(status_code=204)


@router.put("/characters/{character_id}/canon", response_model=CharacterCanonResponse)
def update_character_canon(child_id: str, character_id: str, body: CharacterCanonUpdate, user: User = Depends(require_parent_mode), db: Session = Depends(get_db)) -> CharacterCanonResponse:
    """Parent-mode canonical character edit (immutable edits are snapshotted first)."""
    char = _get_bible_character(character_id, child_id, user, db)

    snapshot_version = None
    # Immutable traits (and the name) drive story/illustration consistency:
    # snapshot the bible before changing them so the edit is auditable/reproducible.
    if body.immutable or body.name is not None:
        bible = db.query(StoryBible).filter(StoryBible.child_id == child_id).first()
        if bible:
            snap = bible_service.snapshot_bible(db, bible)
            snapshot_version = snap.version

    bible_service.update_character_canon(
        db,
        char,
        immutable_patch=body.immutable,
        mutable_patch=body.mutable,
        name=body.name,
        kind=body.kind
    )
    base = _character_to_response(char)
    return CharacterCanonResponse(**base.model_dump(), snapshot_version=snapshot_version)


@router.post("/characters/{character_id}/images", status_code=201, response_model=CharacterImagesResponse)
async def upload_character_images(child_id: str, character_id: str, file: UploadFile | None = File(default=None), files: list[UploadFile] | None = File(default=None), user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CharacterImagesResponse:
    """Upload reference image(s) for a character persona (max 5 per character)."""
    char = _get_bible_character(character_id, child_id, user, db)

    uploads = [f for f in ((files or []) + ([file] if file is not None else [])) if f is not None]
    if not uploads:
        raise HTTPException(status_code=400, detail="No image provided")

    for upload in uploads:
        data = await upload.read()
        if not data:
            raise HTTPException(status_code=400, detail="Empty file")
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=400, detail="Image too large")
        try:
            png, _w, _h = strip_exif_and_normalize(data)
        except InvalidImageError:
            raise HTTPException(status_code=400, detail="Invalid image")

        idx = bible_service.next_ref_image_index(char)
        key = f"derived/{child_id}/characters/{character_id}/ref_{idx}.png"
        get_storage().put_derived(key, png, "image/png")
        try:
            bible_service.add_ref_image_key(db, char, key)
        except bible_service.RefImageLimitError as e:
            raise HTTPException(status_code=400, detail=str(e))

    return CharacterImagesResponse(id=char.id, ref_image_urls=_ref_image_urls(char), ref_image_count=len(char.ref_image_s3_keys or []))


@router.delete("/characters/{character_id}/images/{index}", response_model=CharacterImagesResponse)
def delete_character_image(child_id: str, character_id: str, index: int, user: User = Depends(require_parent_mode), db: Session = Depends(get_db)) -> CharacterImagesResponse:
    """Detach a reference image from a character by index."""
    char = _get_bible_character(character_id, child_id, user, db)
    try:
        bible_service.remove_ref_image_key(db, char, index)
    except IndexError:
        raise HTTPException(status_code=404, detail="Reference image not found")
    # The stored object is deliberately NOT deleted here; storage lifecycle/retention handles it.
    return CharacterImagesResponse(id=char.id, ref_image_urls=_ref_image_urls(char), ref_image_count=len(char.ref_image_s3_keys or []))


@characters_router.get("", response_model=ReusableCharacterList)
def list_reusable_characters(child_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ReusableCharacterList:
    """List characters that can be reused in the child's next book."""
    child = _get_owned_child(child_id, user, db)
    bible = db.query(StoryBible).filter(StoryBible.child_id == child.id).first()
    if not bible:
        return ReusableCharacterList(characters=[])

    chars = db.query(Character).filter(Character.story_bible_id == bible.id, Character.status == "active").all()
    items = []
    for c in chars:
        desc = c.canonical_desc or {}
        items.append(ReusableCharacter(
            id=c.id,
            name=c.name,
            kind=c.kind,
            immutable=desc.get("immutable", {}),
            mutable=desc.get("mutable", {}),
            origin=c.origin or bible_service.ORIGIN_LEGACY,
            ref_image_urls=_ref_image_urls(c),
            used_in_books=bible_service.count_books_featuring(db, child.id, c.name),
            last_used_at=c.updated_at or c.created_at
        ))
    return ReusableCharacterList(characters=items)
