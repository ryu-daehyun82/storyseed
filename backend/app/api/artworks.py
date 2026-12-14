from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from app.core.db import get_db
from app.core.imaging import WEBP_CONTENT_TYPE, make_thumb_bytes
from app.core.logging import get_logger
from app.api.deps import get_current_user
from app.models import User, Child
from app.models.creation import Project, Artwork
from app.core.storage import get_storage, artwork_original_key, artwork_derived_key, media_url
from app.engines.illustration import get_enhanced_key
from app.services.media import strip_exif_and_normalize, sha256_hex, InvalidImageError, MAX_IMAGE_BYTES
from app.schemas.media import ArtworkResponse, ArtworkCompareResponse

router = APIRouter(prefix="/api/v1/projects/{project_id}/artworks", tags=["artworks"])

logger = get_logger(__name__)

MAX_ARTWORKS_PER_PROJECT = 6


def _get_owned_project(project_id: str, user: User, db: Session) -> Project:
    """Verify project ownership and return project or raise 404."""
    project = db.query(Project).join(
        Child, Child.id == Project.child_id
    ).filter(
        Project.id == project_id,
        Project.deleted_at.is_(None),
        Child.user_id == user.id,
        Child.deleted_at.is_(None)
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _order_index(db: Session, project: Project, artwork_id: str) -> int:
    """Return the 0-based position of artwork_id among the project's non-deleted artworks ordered by (created_at asc, id asc)."""
    artwork_ids = db.query(Artwork.id).filter(
        Artwork.project_id == project.id,
        Artwork.deleted_at.is_(None)
    ).order_by(Artwork.created_at.asc(), Artwork.id.asc()).all()
    ids = [row[0] for row in artwork_ids]
    try:
        return ids.index(artwork_id)
    except ValueError:
        return 0


def _to_response(artwork: Artwork, storage, order: int | None = None) -> ArtworkResponse:
    """Build ArtworkResponse from Artwork model."""
    enhanced_key = get_enhanced_key(artwork)
    return ArtworkResponse(
        id=artwork.id,
        project_id=artwork.project_id,
        child_id=artwork.child_id,
        width=artwork.width,
        height=artwork.height,
        content_hash=artwork.content_hash,
        thumb_url=media_url(artwork.s3_key_thumb) if artwork.s3_key_thumb else None,
        original_url=media_url(artwork.s3_key_original),
        enhanced_url=media_url(enhanced_key) if enhanced_key else None,
        order=order
    )


async def _process_one(upload: UploadFile, project: Project, db: Session, *, created_at: datetime | None = None) -> tuple[Artwork, bool]:
    """Process a single artwork upload. Returns (artwork, created)."""
    data = await upload.read()
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image too large")

    try:
        normalized_png, width, height = strip_exif_and_normalize(data)
    except InvalidImageError:
        raise HTTPException(status_code=400, detail="Invalid image file")

    content_hash = sha256_hex(data)

    # 멱등: 같은 프로젝트에 같은 그림을 다시 올리면 기존 Artwork를 그대로 돌려준다(새 행 없음).
    existing = db.query(Artwork).filter(
        Artwork.project_id == project.id,
        Artwork.content_hash == content_hash,
        Artwork.deleted_at.is_(None)
    ).first()
    if existing:
        return (existing, False)

    ext = (upload.filename or "image.png").rsplit(".", 1)[-1].lower() if "." in (upload.filename or "") else "png"

    artwork = Artwork(
        project_id=project.id,
        child_id=project.child_id,
        s3_key_original="",
        content_hash=content_hash,
        width=width,
        height=height,
        created_at=created_at
    )
    db.add(artwork)
    db.flush()

    storage = get_storage()
    orig_key = artwork_original_key(project.child_id, artwork.id, ext)
    norm_key = artwork_derived_key(project.child_id, artwork.id, "normalized", "png")

    storage.put_original(orig_key, data, upload.content_type or "application/octet-stream")
    storage.put_derived(norm_key, normalized_png, "image/png")

    artwork.s3_key_original = orig_key
    artwork.s3_key_normalized = norm_key

    # 그림 고르기 화면(C09)이 목록에서 원본을 그대로 받고 있었다.
    # 프런트는 이미 `thumb_url || original_url` 폴백을 쓰므로 기존 행(NULL)은 그대로 동작한다.
    try:
        thumb_key = artwork_derived_key(project.child_id, artwork.id, "thumb", "webp")
        storage.put_derived(thumb_key, make_thumb_bytes(normalized_png), WEBP_CONTENT_TYPE)
        artwork.s3_key_thumb = thumb_key
    except Exception:
        # 썸네일 실패가 업로드 실패로 이어지면 안 된다 — 경고만 남기고 원본 폴백에 맡긴다.
        artwork.s3_key_thumb = None
        logger.warning("원화 썸네일 생성 실패 — 원본으로 폴백 (artwork=%s)", artwork.id)

    return (artwork, True)


@router.post("/")
async def create_artwork(
    project_id: str,
    file: UploadFile | None = File(None),
    files: list[UploadFile] | None = File(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload and process artwork image(s).

    순서 규약: created_at 오름차순 = 이야기 순서
    (후속 파이프라인이 이 순서로 이야기를 잇는다. Artwork에는 별도 순서 컬럼이 없다.)

    하위호환: 단일 필드 `file`로 오면 기존과 동일한 단일 객체 응답,
    `files`로 오면 ArtworkResponse 리스트 응답.
    """
    project = _get_owned_project(project_id, user, db)

    single_mode = file is not None and not files
    uploads = ([file] if file is not None else []) + (files or [])

    if not uploads:
        raise HTTPException(status_code=400, detail="그림 파일이 필요해요")

    existing_count = db.query(Artwork).filter(
        Artwork.project_id == project.id,
        Artwork.deleted_at.is_(None)
    ).count()

    if existing_count + len(uploads) > MAX_ARTWORKS_PER_PROJECT:
        raise HTTPException(status_code=400, detail=f"그림은 {MAX_ARTWORKS_PER_PROJECT}장까지 올릴 수 있어요")

    artworks = []
    any_created = False
    # created_at 초 단위 서버기본값은 동시 업로드 시 동률이 되어 순서가 깨지므로,
    # 업로드 순서를 마이크로초(ms) 단위로 명시 부여한다.
    base_ts = datetime.now(timezone.utc)
    for i, upload in enumerate(uploads):
        artwork, created = await _process_one(upload, project, db, created_at=base_ts + timedelta(milliseconds=i))
        artworks.append(artwork)
        if created:
            any_created = True

    db.commit()
    for artwork in artworks:
        db.refresh(artwork)

    storage = get_storage()
    responses = [
        _to_response(artwork, storage, order=_order_index(db, project, artwork.id))
        for artwork in artworks
    ]

    status_code = 201 if any_created else 200
    if single_mode:
        return JSONResponse(status_code=status_code, content=responses[0].model_dump())
    return JSONResponse(status_code=status_code, content=[r.model_dump() for r in responses])


@router.get("/", response_model=list[ArtworkResponse])
def list_artworks(
    project_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
) -> list[ArtworkResponse]:
    """List all artworks in a project.

    순서 규약: created_at 오름차순 = 이야기 순서
    (후속 파이프라인이 이 순서로 이야기를 잇는다.)
    """
    project = _get_owned_project(project_id, user, db)

    artworks = db.query(Artwork).filter(
        Artwork.project_id == project.id,
        Artwork.deleted_at.is_(None)
    ).order_by(Artwork.created_at.asc(), Artwork.id.asc()).all()

    storage = get_storage()
    return [
        _to_response(artwork, storage, order=i)
        for i, artwork in enumerate(artworks)
    ]


@router.get("/{artwork_id}/compare", response_model=ArtworkCompareResponse)
def compare_artwork(
    project_id: str,
    artwork_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ArtworkCompareResponse:
    """원본과 보정본을 나란히 비교하기 위한 URL 쌍 (타인 프로젝트는 404)."""
    project = _get_owned_project(project_id, user, db)
    artwork = db.query(Artwork).filter(
        Artwork.id == artwork_id,
        Artwork.project_id == project.id,
        Artwork.deleted_at.is_(None),
    ).first()
    if not artwork:
        raise HTTPException(status_code=404, detail="Artwork not found")
    storage = get_storage()
    original_url = media_url(artwork.s3_key_original) if artwork.s3_key_original else None
    enhanced_key = get_enhanced_key(artwork)
    enhanced_url = media_url(enhanced_key) if enhanced_key else None
    status = "ready" if enhanced_url else "pending"
    return ArtworkCompareResponse(
        original_url=original_url,
        enhanced_url=enhanced_url,
        status=status,
    )
