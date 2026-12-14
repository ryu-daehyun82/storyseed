import asyncio
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.models.ops import GenerationJob, JobStep
from app.workers.events import EventBus, JobEvent, PROGRESS_BY_STEP
from app.workers.state_machine import MAX_STEP_ATTEMPTS, STEP_ORDER


class PipelineInputError(RuntimeError):
    """입력 부재 등 재시도가 무의미한 파이프라인 오류 (error_code 지정).

    Args:
        detail: 선택사항. 구조화된 오류 정보 dict — job.error_detail에 병합됨.
    """

    def __init__(self, message: str, error_code: str, detail=None):
        super().__init__(message)
        self.error_code = error_code
        self.detail = detail


# 단계 재시도 전 대기 시간(초). attempt 인덱스로 조회하고 범위를 넘으면 마지막 값을 쓴다.
# 429(요청 한도) 같은 일시적 오류는 즉시 재시도하면 그대로 또 실패한다.
STEP_RETRY_DELAYS = [3, 8, 20]

RETRY_MESSAGE = "조금 붐비네요 — 잠시 후 다시 시도할게요"

# 3~9세 아동에게 그대로 노출되는 문구다. 기술 용어를 쓰지 않는다.
GPU_UNAVAILABLE_MESSAGE = "그림 만드는 곳이 지금 점검 중이에요 — 잠시 뒤에 다시 해볼까요?"


def retry_delay_for(attempt: int) -> int:
    """attempt(1-based)에 해당하는 재시도 대기 초를 돌려준다."""
    index = max(0, attempt - 1)
    if index >= len(STEP_RETRY_DELAYS):
        return STEP_RETRY_DELAYS[-1]
    return STEP_RETRY_DELAYS[index]


async def _retry_sleep(seconds: float) -> None:
    """재시도 대기. 테스트에서 monkeypatch로 즉시 반환시킬 수 있도록 분리한다."""
    await asyncio.sleep(seconds)


def _utcnow() -> datetime:
    """Return current UTC datetime."""
    return datetime.now(timezone.utc)


def _make_mock_handler(step_name: str) -> Callable:
    """Create a mock async handler for a given step."""

    async def mock_handler(
        db: Session, job: GenerationJob, ctx: dict[str, Any]
    ) -> dict[str, Any]:
        return {"step": step_name, "mock": True, "inputs": sorted(ctx.keys())}

    return mock_handler


STEP_HANDLERS: dict[str, Callable] = {
    step: _make_mock_handler(step) for step in STEP_ORDER
}


def register_handler(step: str, fn: Callable) -> None:
    """Register a custom handler for a step.

    Args:
        step: Step name from STEP_ORDER.
        fn: Async callable with signature (db: Session, job: GenerationJob, ctx: dict) -> dict.

    Raises:
        ValueError: If step is not in STEP_ORDER.
    """
    if step not in STEP_ORDER:
        raise ValueError(f"Unknown step: {step}. Valid steps: {STEP_ORDER}")
    STEP_HANDLERS[step] = fn


def create_job(
    db: Session,
    project_id: str,
    kind: str = "full",
    idempotency_key: str | None = None,
) -> GenerationJob:
    """Create a new GenerationJob or return existing one if idempotency_key matches.

    Args:
        db: SQLAlchemy session.
        project_id: Project identifier.
        kind: Job kind (default "full").
        idempotency_key: Optional idempotency key for deduplication.

    Returns:
        GenerationJob instance.
    """
    if idempotency_key is not None:
        existing = db.query(GenerationJob).filter(
            GenerationJob.project_id == project_id,
            GenerationJob.idempotency_key == idempotency_key,
        ).first()
        if existing:
            return existing

    job = GenerationJob(
        project_id=project_id,
        kind=kind,
        idempotency_key=idempotency_key,
        status="QUEUED",
        queued_at=_utcnow(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


async def run_job(
    db: Session,
    job_id: str,
    event_bus: EventBus,
) -> GenerationJob:
    """Execute a GenerationJob through all pipeline steps.

    Args:
        db: SQLAlchemy session.
        job_id: Job UUID.
        event_bus: Event bus for publishing job events.

    Returns:
        Updated GenerationJob instance.

    Raises:
        ValueError: If job not found.
    """
    job = db.get(GenerationJob, job_id)
    if not job:
        raise ValueError(f"Job {job_id} not found")

    if job.status != "QUEUED":
        return job

    job.started_at = _utcnow()
    ctx: dict[str, Any] = {}

    for step in STEP_ORDER:
        attempt = 1
        while True:
            job.status = step
            db.commit()

            step_started = _utcnow()
            step_row = JobStep(
                job_id=job.id,
                step_name=step,
                engine="mock",
                attempt=attempt,
                status="running",
                started_at=step_started,
            )
            db.add(step_row)
            db.commit()

            try:
                output = await STEP_HANDLERS[step](db, job, ctx)

                step_finished = _utcnow()
                step_row.status = "done"
                step_row.output_ref = output
                step_row.finished_at = step_finished
                step_row.latency_ms = int(
                    (step_finished - step_started).total_seconds() * 1000
                )
                db.commit()

                ctx[step] = output
                await event_bus.publish(
                    JobEvent(
                        job_id=job.id,
                        status=step,
                        step=step,
                        progress=PROGRESS_BY_STEP.get(step, 0.0),
                        message=f"{step} done",
                    )
                )
                break

            except Exception as exc:
                # flush 실패로 세션이 롤백 대기 상태일 수 있다 — 먼저 정리해야
                # 아래 오류 기록 commit 자체가 PendingRollbackError로 또 죽지 않는다.
                try:
                    db.rollback()
                except Exception:  # 롤백조차 실패해도 오류 기록은 시도한다
                    pass
                step_finished = _utcnow()
                step_row.status = "failed"
                step_row.finished_at = step_finished
                step_row.latency_ms = int(
                    (step_finished - step_started).total_seconds() * 1000
                )
                step_row.output_ref = {"error": str(exc)}
                db.commit()

                max_attempts = MAX_STEP_ATTEMPTS.get(step, 1)
                if attempt < max_attempts and not isinstance(exc, PipelineInputError):
                    delay = retry_delay_for(attempt)
                    # 대기 중에도 화면이 멈춘 것처럼 보이지 않게 상태를 알린다
                    await event_bus.publish(
                        JobEvent(
                            job_id=job.id,
                            status=step,
                            step=step,
                            progress=PROGRESS_BY_STEP.get(step, 0.0),
                            message=f"{RETRY_MESSAGE} ({delay}초)",
                        )
                    )
                    await _retry_sleep(delay)
                    attempt += 1
                    continue
                else:
                    job.status = "FAILED"
                    # handlers -> pipeline 방향 import 가 있어 최상단에서 끌어오면 순환이 된다
                    from app.engines.illustration import GpuBackendUnavailableError

                    gpu_down = isinstance(exc, GpuBackendUnavailableError)
                    job.error_code = (
                        "GPU_UNAVAILABLE" if gpu_down
                        else (getattr(exc, "error_code", None) or f"{step}_FAILED")
                    )
                    error_detail = {
                        "step": step,
                        "attempts": attempt,
                        "error": str(exc),
                    }
                    exc_detail = getattr(exc, "detail", None)
                    if isinstance(exc_detail, dict):
                        error_detail["detail"] = exc_detail
                    job.error_detail = error_detail
                    job.finished_at = _utcnow()
                    db.commit()
                    await event_bus.publish(
                        JobEvent(
                            job_id=job.id,
                            status="FAILED",
                            step=step,
                            progress=PROGRESS_BY_STEP.get(step, 0.0),
                            # 운영자용 원문은 error_detail 에 남기고, 화면에는 안내를 보낸다
                            message=GPU_UNAVAILABLE_MESSAGE if gpu_down else str(exc),
                            error_code=job.error_code,
                        )
                    )
                    return job

    job.status = "DONE"
    job.finished_at = _utcnow()
    db.commit()
    await event_bus.publish(
        JobEvent(
            job_id=job.id,
            status="DONE",
            step="PUBLISH",
            progress=1.0,
            message="completed",
        )
    )
    return job
