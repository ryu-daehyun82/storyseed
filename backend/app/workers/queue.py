from app.core.config import get_settings
from app.core.db import SessionLocal
from app.workers.pipeline import run_job
from app.workers.events import get_event_bus
from app.workers.handlers import register_all

register_all()
from arq.connections import RedisSettings


class QueueUnavailableError(Exception):
    """Raised when the arq/redis queue cannot be reached."""


async def generate_book(ctx: dict, job_id: str) -> None:
    """Arq task function to generate a book."""
    db = SessionLocal()
    try:
        await run_job(db, job_id, get_event_bus())
    finally:
        db.close()


# 90분 — 2단 구성(gpu2)이 12쪽에 51분 걸린다(1단 39.7 + 2단 11.5, 실측).
# 30분으로 두면 gpu2 는 구조적으로 매번 타임아웃이다. 20쪽이면 85분까지 간다.
# OpenAI 경로는 3~5분이라 이 값이 늘어도 손해가 없다 — 실패를 늦게 알 뿐이다.
JOB_TIMEOUT_SECONDS = 90 * 60


class WorkerSettings:
    functions = [generate_book]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    job_timeout = JOB_TIMEOUT_SECONDS
    max_tries = 1  # 파이프라인이 단계별 재시도를 자체 구현하므로 arq 레벨 재시도는 중복 비용(이미지 재생성) 유발
    # 예전에는 삽화 단계가 긴 쓰기 트랜잭션을 유지해 잡 2개가 겹치면 "database is locked"로
    # 죽었기에 직렬화(1)했다. 이제 핸들러가 외부 API 대기 전마다 커밋해 쓰기 트랜잭션이
    # 수 초를 넘지 않으므로 동시 2건까지 허용한다. SQLite는 여전히 writer가 하나이므로
    # 보수적으로 2에서 시작하고, Postgres 전환 시 상향한다.
    max_jobs = 2
    keep_result = 3600  # 결과 1시간 보관(디버깅용)

    @staticmethod
    async def on_startup(ctx):
        """워커 기동 시 중단된 잡 복구: 터미널 상태가 아닌 잡을 FAILED로 마킹"""
        try:
            from app.core.db import SessionLocal
            from app.models import GenerationJob
            from datetime import datetime

            terminal_states = {"DONE", "FAILED"}
            session = SessionLocal()
            try:
                stuck_jobs = session.query(GenerationJob).filter(
                    ~GenerationJob.status.in_(terminal_states)
                ).all()
                count = len(stuck_jobs)
                for job in stuck_jobs:
                    job.status = "FAILED"
                    job.error_code = "WORKER_RESTARTED"
                    job.finished_at = datetime.utcnow()
                session.commit()
                print(f"[WorkerStartup] Recovered {count} stuck job(s) from previous worker shutdown", flush=True)
            finally:
                session.close()
        except Exception as e:
            print(f"[WorkerStartup] Error during stuck job recovery: {e}", flush=True)

        # 로컬 STT 모델 예열 — 첫 책 생성이 모델 적재(수십 초)를 기다리지 않도록 미리 올린다.
        # 예열은 백그라운드 태스크로 띄워 워커 기동 자체를 막지 않는다. 실패해도 무시한다
        # (첫 요청 시 재시도하고, 그래도 실패하면 OpenAI로 폴백한다).
        try:
            settings = get_settings()
            if (settings.stt_provider or "").strip().lower() == "local" and settings.stt_warmup:
                import asyncio
                from app.engines.local_stt import warmup as stt_warmup
                asyncio.create_task(stt_warmup())
                print("[WorkerStartup] 로컬 STT 예열을 백그라운드로 시작합니다", flush=True)
        except Exception as e:
            print(f"[WorkerStartup] 로컬 STT 예열 시작 실패(무시): {e}", flush=True)


async def enqueue_generate(job_id: str) -> None:
    """Enqueue a generate_book job to the Arq queue."""
    from arq import create_pool

    try:
        pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
        await pool.enqueue_job("generate_book", job_id)
        await pool.close()
    except QueueUnavailableError:
        raise
    except Exception as exc:
        raise QueueUnavailableError(str(exc)) from exc
