from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.api.deps import get_current_user
from app.models import User, Child
from app.models.creation import Project, Artwork, VoiceNote
from app.models.ops import GenerationJob, JobStep
from app.schemas.jobs import JobCreateRequest, JobResponse, JobStepInfo, JobDetailResponse
from app.workers.pipeline import create_job
from app.workers.queue import enqueue_generate, QueueUnavailableError

router = APIRouter(prefix="/api/v1", tags=["jobs"])


def _get_owned_project(project_id: str, user: User, db: Session) -> Project:
    project = (
        db.query(Project)
        .join(Child, Child.id == Project.child_id)
        .filter(
            Project.id == project_id,
            Project.deleted_at.is_(None),
            Child.user_id == user.id,
            Child.deleted_at.is_(None),
        )
        .first()
    )
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.post("/projects/{project_id}/jobs", status_code=201, response_model=JobResponse)
async def create_generation_job(
    project_id: str,
    body: JobCreateRequest,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobResponse:
    project = _get_owned_project(project_id, user, db)
    has_artwork = (
        db.query(Artwork.id)
        .filter(Artwork.project_id == project.id, Artwork.deleted_at.is_(None))
        .first()
        is not None
    )
    has_voice = (
        db.query(VoiceNote.id)
        .filter(VoiceNote.project_id == project.id, VoiceNote.deleted_at.is_(None))
        .first()
        is not None
    )
    if not has_artwork and not has_voice:
        raise HTTPException(status_code=422, detail="그림이나 이야기 중 하나는 필요해요")
    job = create_job(db, project.id, kind=body.kind, idempotency_key=body.idempotency_key)
    queued = True
    try:
        await enqueue_generate(job.id)
    except QueueUnavailableError:
        queued = False
        response.status_code = 202
    return JobResponse(id=job.id, status=job.status, kind=job.kind, queued_at=job.queued_at, queued=queued)


@router.get("/jobs/{job_id}", response_model=JobDetailResponse)
def get_job(
    job_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobDetailResponse:
    job = (
        db.query(GenerationJob)
        .join(Project, Project.id == GenerationJob.project_id)
        .join(Child, Child.id == Project.child_id)
        .filter(
            GenerationJob.id == job_id,
            Child.user_id == user.id,
            Child.deleted_at.is_(None),
        )
        .first()
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    steps = (
        db.query(JobStep)
        .filter(JobStep.job_id == job.id)
        .order_by(JobStep.started_at, JobStep.attempt)
        .all()
    )
    return JobDetailResponse(
        id=job.id,
        status=job.status,
        error_code=job.error_code,
        total_cost_usd=float(job.total_cost_usd or 0),
        steps=[
            JobStepInfo(
                step_name=s.step_name,
                status=s.status,
                attempt=s.attempt,
                latency_ms=s.latency_ms,
            )
            for s in steps
        ],
    )
