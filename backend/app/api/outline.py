"""챕터 개입(아웃라인) API."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.api.deps import get_current_user
from app.models import User, Child
from app.models.creation import Project, Artwork, VoiceNote
from app.models.ops import GenerationJob
from app.engines.context_builder import age_from_birth
from app.engines.llm_router import get_router
from app.engines.outline import OutlineGenerationError, generate_outline, to_response_dict
from app.services import bible_service
from app.schemas.outline import ConfirmRequest, OutlineResponse

router = APIRouter(prefix="/api/v1", tags=["outline"])


def _get_owned_job_context(job_id: str, user: User, db: Session) -> tuple[GenerationJob, Project, Child]:
    """소유권을 확인하고 Job, Project, Child를 반환한다(타인 job은 404)."""
    result = (
        db.query(GenerationJob, Project, Child)
        .join(Project, Project.id == GenerationJob.project_id)
        .join(Child, Child.id == Project.child_id)
        .filter(
            GenerationJob.id == job_id,
            Child.user_id == user.id,
            Child.deleted_at.is_(None),
            Project.deleted_at.is_(None),
        )
        .first()
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return result


def _artwork_summary(db: Session, project: Project) -> str:
    """원화 understanding에서 물체 라벨·장면·분위기 요약 문자열을 만든다."""
    artworks = (
        db.query(Artwork)
        .filter(Artwork.project_id == project.id, Artwork.deleted_at.is_(None))
        .order_by(Artwork.created_at.asc(), Artwork.id.asc())
        .limit(5)
        .all()
    )
    labels: list[str] = []
    scene_guesses: list[str] = []
    moods: list[str] = []
    for row in artworks:
        understanding = row.understanding or {}
        for obj in (understanding.get("objects") or []):
            if isinstance(obj, dict) and obj.get("label"):
                label = str(obj["label"])
                if label not in labels:
                    labels.append(label)
        scene = understanding.get("scene_guess")
        if isinstance(scene, str) and scene.strip() and scene.strip() not in scene_guesses:
            scene_guesses.append(scene.strip())
        mood = understanding.get("mood")
        if isinstance(mood, str) and mood.strip() and mood.strip() not in moods:
            moods.append(mood.strip())

    parts: list[str] = []
    if labels:
        parts.append(", ".join(labels[:3]))
    if scene_guesses:
        parts.append("장면: " + scene_guesses[0])
    if moods:
        parts.append("분위기: " + moods[0])
    return " / ".join(parts)


def _speech_text(db: Session, project: Project) -> str:
    """음성 메모에서 정제 텍스트(없으면 원 전사)를 모은다."""
    notes = (
        db.query(VoiceNote)
        .filter(VoiceNote.project_id == project.id, VoiceNote.deleted_at.is_(None))
        .order_by(VoiceNote.created_at.asc(), VoiceNote.id.asc())
        .limit(5)
        .all()
    )
    pieces: list[str] = []
    for v in notes:
        cleaned = (v.understanding or {}).get("cleaned_text")
        if isinstance(cleaned, str) and cleaned.strip():
            pieces.append(cleaned.strip())
        elif v.transcript and v.transcript.strip():
            pieces.append(v.transcript.strip())
    return " ".join(pieces).strip()


def _save_options(db: Session, project: Project, patch: dict) -> None:
    """project.options를 새 dict로 재할당해 저장한다(JSON 변경추적 함정 회피)."""
    opts = dict(project.options or {})
    opts.update(patch)
    project.options = opts
    db.add(project)
    db.commit()


@router.get("/jobs/{job_id}/outline", response_model=OutlineResponse)
async def get_outline(
    job_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OutlineResponse:
    """저장된 아웃라인을 반환하고, 없으면 그 자리에서 생성한다."""
    _job, project, child = _get_owned_job_context(job_id, user, db)
    opts = project.options or {}
    stored = opts.get("outline")
    if isinstance(stored, dict) and stored.get("chapters"):
        return OutlineResponse(
            **{
                "status": opts.get("outline_status") or "awaiting_input",
                "chapters": stored["chapters"],
            }
        )

    artwork_summary = _artwork_summary(db, project)
    speech_text = _speech_text(db, project)
    if not artwork_summary and not speech_text:
        raise HTTPException(status_code=422, detail="그림이나 이야기가 필요해요")

    child_age = age_from_birth(child.birth_year_month)
    bible_characters = (bible_service.load_bible_context(db, child.id) or {}).get("characters") or []
    router_obj = get_router()
    try:
        outline = await generate_outline(
            db,
            router_obj,
            project=project,
            child_age=child_age,
            artwork_summary=artwork_summary,
            speech_text=speech_text,
            bible_characters=bible_characters,
        )
    except OutlineGenerationError:
        raise HTTPException(status_code=503, detail="이야기 뼈대를 만들지 못했어요")

    payload = to_response_dict(outline, "awaiting_input")
    status_value = opts.get("outline_status") or "awaiting_input"
    _save_options(db, project, {"outline": payload, "outline_status": status_value})
    return OutlineResponse(**{"status": status_value, "chapters": payload["chapters"]})


@router.post("/jobs/{job_id}/outline/confirm", status_code=202)
def confirm_outline(
    job_id: str,
    body: ConfirmRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """개입 내용을 저장하고 아웃라인을 확정한다(choice_id는 라벨로 해석해 함께 저장)."""
    _job, project, _child = _get_owned_job_context(job_id, user, db)
    opts = project.options or {}
    stored = opts.get("outline") or {}
    chapters = stored.get("chapters") or []

    label_by_chapter: dict[int, dict[str, str]] = {}
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        idx = ch.get("index")
        if not isinstance(idx, int):
            continue
        labels: dict[str, str] = {}
        for o in (ch.get("options") or []):
            if isinstance(o, dict) and o.get("id"):
                labels[str(o["id"])] = str(o.get("label") or "")
        label_by_chapter[idx] = labels

    resolved: list[dict] = []
    for item in body.interventions:
        label = (
            label_by_chapter.get(item.chapter_index, {}).get(item.choice_id)
            if item.choice_id
            else None
        )
        resolved.append(
            {
                "chapter_index": item.chapter_index,
                "choice_id": item.choice_id,
                "choice_label": label,
                "text": item.text,
                "by": item.by,
            }
        )

    _save_options(db, project, {"outline_interventions": resolved, "outline_status": "confirmed"})
    return Response(status_code=202)
