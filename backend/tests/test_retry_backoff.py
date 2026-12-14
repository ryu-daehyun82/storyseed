"""단계 재시도 백오프 테스트 — 429 같은 일시적 오류에 즉시 재시도하지 않는다."""

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.workers import pipeline
from app.workers.events import InMemoryEventBus
from app.workers.pipeline import (
    STEP_HANDLERS,
    STEP_RETRY_DELAYS,
    PipelineInputError,
    RETRY_MESSAGE,
    create_job,
    register_handler,
    retry_delay_for,
    run_job,
)
from app.workers.state_machine import MAX_STEP_ATTEMPTS
from tests.test_handlers import make_world, wire_fakes


@pytest.fixture
def db_session():
    """인메모리 SQLite 데이터베이스 세션."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(autouse=True)
def restore_handlers():
    """각 테스트 후 핸들러 복원."""
    snapshot = dict(STEP_HANDLERS)
    yield
    STEP_HANDLERS.clear()
    STEP_HANDLERS.update(snapshot)


@pytest.fixture(autouse=True)
def no_real_sleep(monkeypatch):
    """실제 대기 없이 호출 인자만 기록한다."""
    calls = []

    async def fake_sleep(seconds):
        calls.append(seconds)

    monkeypatch.setattr(pipeline, "_retry_sleep", fake_sleep)
    return calls


def test_retry_delay_for_indexes_and_clamps():
    """재시도 지연은 attempt 인덱스로 조회하고 범위를 넘으면 마지막 값으로 고정된다."""
    assert retry_delay_for(1) == 3
    assert retry_delay_for(2) == 8
    assert retry_delay_for(3) == 20
    assert retry_delay_for(99) == STEP_RETRY_DELAYS[-1]


def test_failed_step_sleeps_before_retry(db_session, no_real_sleep):
    """실패한 단계는 재시도 전에 대기하고, 대기 중임을 이벤트로 알린다."""
    project, storage = make_world(db_session, approval_mode=True)
    wire_fakes(storage)

    attempts = []

    async def failing_handler(db, job, ctx):
        """항상 429로 실패하는 핸들러."""
        attempts.append(1)
        raise RuntimeError("429 rate limit")

    register_handler("ILLUSTRATION", failing_handler)

    job = create_job(db_session, project.id)
    bus = InMemoryEventBus()
    result = asyncio.run(run_job(db_session, job.id, bus))

    assert result.status == "FAILED"
    # 3회 시도 사이에 2번 대기
    assert len(attempts) == MAX_STEP_ATTEMPTS["ILLUSTRATION"] == 3
    assert no_real_sleep == [3, 8]

    published = bus.events.get(result.id, [])
    retry_events = [e for e in published if (e.message or "").startswith(RETRY_MESSAGE)]
    assert len(retry_events) == 2


def test_pipeline_input_error_fails_immediately(db_session, no_real_sleep):
    """PipelineInputError는 재시도해도 소용없으므로 대기 없이 즉시 실패한다."""
    project, storage = make_world(db_session, approval_mode=True)
    wire_fakes(storage)

    call_count = [0]

    async def input_error_handler(db, job, ctx):
        """입력 부재 오류를 내는 핸들러."""
        call_count[0] += 1
        raise PipelineInputError("없어요", error_code="INPUT_MISSING")

    register_handler("ILLUSTRATION", input_error_handler)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    assert result.status == "FAILED"
    assert result.error_code == "INPUT_MISSING"
    assert no_real_sleep == []
    assert call_count[0] == 1


def test_illustration_allows_three_attempts():
    """ILLUSTRATION만 3회로 상향되고 다른 단계는 그대로다."""
    assert MAX_STEP_ATTEMPTS["ILLUSTRATION"] == 3
    assert MAX_STEP_ATTEMPTS["STORY"] == 2
    assert MAX_STEP_ATTEMPTS["VALIDATE"] == 3
    assert MAX_STEP_ATTEMPTS["LAYOUT"] == 2
