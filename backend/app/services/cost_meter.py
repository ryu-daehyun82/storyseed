from sqlalchemy.orm import Session
from app.models.ops import JobStep
from app.engines.llm_router import LLMResult

def record_llm_step(
    db: Session,
    *,
    job_id: str | None,
    step_name: str,
    engine: str,
    result: LLMResult,
    prompt_version_id: str | None = None,
    status: str = "done"
) -> JobStep | None:
    if job_id is None:
        return None
    step = JobStep(
        job_id=job_id,
        step_name=step_name,
        engine=engine,
        provider=result.model,
        prompt_version_id=prompt_version_id,
        status=status,
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms
    )
    db.add(step)
    db.flush()
    return step
