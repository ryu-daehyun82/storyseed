from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.db import get_db
from app.api.deps import get_current_user
from app.models import User, Child
from app.models.creation import Project, Artwork
from app.schemas.projects import (
    DEFAULT_PAGE_COUNT,
    ProjectCreateRequest,
    ProjectPatchRequest,
    ProjectResponse,
    ProjectFromArtworksRequest,
    ProjectFromArtworksResponse,
    normalize_lesson,
)
from app.engines.illustration import resolve_artwork_mode

router = APIRouter(prefix="/api/v1/children/{child_id}/projects", tags=["projects"])
project_router = APIRouter(prefix="/api/v1/projects", tags=["projects"])

# 한 프로젝트에 담을 수 있는 원화 최대 장수 (app/api/artworks.py와 동일해야 한다)
MAX_ARTWORKS_PER_PROJECT = 6


def _get_owned_child(child_id: str, user: User, db: Session) -> Child:
    child = db.query(Child).filter(
        Child.id == child_id,
        Child.user_id == user.id,
        Child.deleted_at.is_(None),
    ).first()
    if not child:
        raise HTTPException(status_code=404, detail="Child not found")
    return child


def _get_owned_project(project_id: str, user: User, db: Session) -> Project:
    project = db.query(Project).join(
        Child, Child.id == Project.child_id
    ).filter(
        Project.id == project_id,
        Project.deleted_at.is_(None),
        Child.user_id == user.id,
        Child.deleted_at.is_(None),
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _project_response(project: Project) -> ProjectResponse:
    resp = ProjectResponse.model_validate(project)
    resp.artwork_mode = resolve_artwork_mode((project.options or {}).get("artwork_mode"))
    resp.lesson = (project.options or {}).get("lesson")
    return resp


@router.post("/", status_code=201, response_model=ProjectResponse)
async def create_project(
    child_id: str,
    body: ProjectCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    child = _get_owned_child(child_id, user, db)
    options: dict = {"artwork_mode": resolve_artwork_mode(body.artwork_mode)}
    lesson = normalize_lesson(body.lesson)
    if lesson is not None:
        options["lesson"] = lesson
    project = Project(
        child_id=child.id,
        title_hint=body.title_hint,
        status="draft",
        target_page_count=body.target_page_count or DEFAULT_PAGE_COUNT,
        options=options,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_response(project)


@router.post("/from-artworks", status_code=201, response_model=ProjectFromArtworksResponse)
def create_project_from_artworks(
    child_id: str,
    body: ProjectFromArtworksRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """이미 올린 원화를 골라 새 이야기(프로젝트)를 만든다.

    복제 규약:
    - 스토리지 키(s3_key_*)는 **같은 키를 재사용**한다. 파일을 복사하지 않으므로
      원본은 그대로 남고 스토리지도 낭비되지 않는다.
    - understanding(그림 분석 결과, enhanced_key 포함)도 복사해 재분석·재보정 비용을 아낀다.
    - 이야기 입력(음성/텍스트)은 복사하지 않는다 — 새 이야기이므로 사용자가 새로 넣는다.
    - 원본 프로젝트/원화는 어떤 경우에도 변경하지 않는다.
    """
    child = _get_owned_child(child_id, user, db)

    # 입력 순서를 보존하며 id 중복 제거
    wanted: list[str] = []
    seen: set[str] = set()
    for aid in body.artwork_ids:
        if aid not in seen:
            wanted.append(aid)
            seen.add(aid)

    if len(wanted) > MAX_ARTWORKS_PER_PROJECT:
        raise HTTPException(status_code=400, detail=f"그림은 {MAX_ARTWORKS_PER_PROJECT}장까지 고를 수 있어요")

    # 소유 검사: 이 자녀의 살아있는 원화만 허용 (타인/없는 id는 404)
    artworks = db.query(Artwork).filter(
        Artwork.id.in_(wanted),
        Artwork.child_id == child.id,
        Artwork.deleted_at.is_(None),
    ).all()
    artwork_by_id = {a.id: a for a in artworks}
    for aid in wanted:
        if aid not in artwork_by_id:
            raise HTTPException(status_code=404, detail="Artwork not found")

    # (project_id, content_hash) 유니크 제약 때문에 같은 그림은 한 번만 담는다
    sources = []
    seen_hashes: set[str] = set()
    for aid in wanted:
        artwork = artwork_by_id[aid]
        if artwork.content_hash not in seen_hashes:
            sources.append(artwork)
            seen_hashes.add(artwork.content_hash)

    options: dict = {"artwork_mode": resolve_artwork_mode(body.artwork_mode)}
    lesson = normalize_lesson(body.lesson)
    if lesson is not None:
        options["lesson"] = lesson

    project = Project(
        child_id=child.id,
        title_hint=body.title_hint,
        status="draft",
        target_page_count=body.target_page_count or DEFAULT_PAGE_COUNT,
        options=options,
    )
    db.add(project)
    db.flush()

    # created_at 오름차순 = 이야기 순서 (artworks.py와 동일 규약)
    base_ts = datetime.now(timezone.utc)
    for i, src in enumerate(sources):
        db.add(Artwork(
            project_id=project.id,
            child_id=child.id,
            s3_key_original=src.s3_key_original,
            s3_key_normalized=src.s3_key_normalized,
            s3_key_thumb=src.s3_key_thumb,
            width=src.width,
            height=src.height,
            content_hash=src.content_hash,
            has_face_photo=src.has_face_photo,
            understanding=dict(src.understanding) if isinstance(src.understanding, dict) else None,
            created_at=base_ts + timedelta(milliseconds=i),
        ))

    db.commit()
    return ProjectFromArtworksResponse(id=project.id, artwork_count=len(sources))


@router.get("/", response_model=list[ProjectResponse])
def list_projects(
    child_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    child = _get_owned_child(child_id, user, db)
    projects = (
        db.query(Project)
        .filter(Project.child_id == child.id, Project.deleted_at.is_(None))
        .order_by(Project.created_at.desc())
        .all()
    )
    return [_project_response(p) for p in projects]


@project_router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    body: ProjectPatchRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = _get_owned_project(project_id, user, db)
    options = dict(project.options or {})
    changed = False
    if body.artwork_mode is not None:
        options["artwork_mode"] = resolve_artwork_mode(body.artwork_mode)
        changed = True
    if body.lesson is not None:
        lesson = normalize_lesson(body.lesson)
        if lesson is None:
            options.pop("lesson", None)  # 빈 lesson이 오면 교훈 해제
        else:
            options["lesson"] = lesson
        changed = True
    if body.target_page_count is not None:
        # target_page_count는 options JSON이 아니라 실제 컬럼이므로 changed 플래그와 무관하게 반영한다
        project.target_page_count = body.target_page_count
    if changed:
        # SQLite JSON 컬럼은 in-place 변경을 추적하지 않으므로 새 dict 재할당 필수
        project.options = options
    db.commit()
    db.refresh(project)
    return _project_response(project)
