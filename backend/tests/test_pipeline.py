import asyncio
import pytest
from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, Project
from app.models.ops import GenerationJob, JobStep
from app.workers.pipeline import (
    STEP_HANDLERS,
    _make_mock_handler,
    register_handler,
    create_job,
    run_job,
)
from app.workers.state_machine import STEP_ORDER, MAX_STEP_ATTEMPTS, is_valid_transition
from app.workers.events import InMemoryEventBus


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def project(db_session):
    user = User(email="pipe@test.com", display_name="parent")
    db_session.add(user)
    db_session.flush()
    child = Child(user_id=user.id, nickname="kid", birth_year_month=date(2019, 1, 1))
    db_session.add(child)
    db_session.flush()
    project = Project(child_id=child.id)
    db_session.add(project)
    db_session.commit()
    return project


@pytest.fixture(autouse=True)
def restore_handlers():
    # 다른 모듈(app.workers.queue)이 실핸들러를 등록했을 수 있으므로
    # 이 파일의 테스트는 항상 mock 핸들러 상태에서 시작한다.
    snapshot = dict(STEP_HANDLERS)
    STEP_HANDLERS.clear()
    STEP_HANDLERS.update({step: _make_mock_handler(step) for step in STEP_ORDER})
    yield
    STEP_HANDLERS.clear()
    STEP_HANDLERS.update(snapshot)


def test_run_job_happy_path(db_session, project):
    job = create_job(db_session, project.id)
    assert job.status == "QUEUED" and job.queued_at is not None
    bus = InMemoryEventBus()
    result = asyncio.run(run_job(db_session, job.id, bus))
    assert result.status == "DONE"
    assert result.finished_at is not None
    steps = db_session.query(JobStep).filter(JobStep.job_id == job.id).all()
    assert len(steps) == 7
    assert all(s.status == "done" for s in steps)
    assert [s.step_name for s in steps] == STEP_ORDER
    events = bus.events[job.id]
    progresses = [e.progress for e in events]
    assert progresses == sorted(progresses)
    assert progresses[-1] == 1.0
    assert events[-1].status == "DONE"


def test_retry_then_success(db_session, project):
    calls = {"n": 0}

    async def flaky(db, job, ctx):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient")
        return {"ok": True}

    register_handler("STORY", flaky)
    job = create_job(db_session, project.id)
    bus = InMemoryEventBus()
    result = asyncio.run(run_job(db_session, job.id, bus))
    assert result.status == "DONE"
    story_steps = (
        db_session.query(JobStep)
        .filter(JobStep.job_id == job.id, JobStep.step_name == "STORY")
        .order_by(JobStep.attempt)
        .all()
    )
    assert [(s.attempt, s.status) for s in story_steps] == [(1, "failed"), (2, "done")]


def test_retry_exhausted_fails(db_session, project):
    async def always_fail(db, job, ctx):
        raise RuntimeError("boom")

    register_handler("VALIDATE", always_fail)
    job = create_job(db_session, project.id)
    bus = InMemoryEventBus()
    result = asyncio.run(run_job(db_session, job.id, bus))
    assert result.status == "FAILED"
    assert result.error_code == "VALIDATE_FAILED"
    assert result.finished_at is not None
    validate_steps = (
        db_session.query(JobStep)
        .filter(JobStep.job_id == job.id, JobStep.step_name == "VALIDATE")
        .all()
    )
    assert len(validate_steps) == MAX_STEP_ATTEMPTS["VALIDATE"]
    assert all(s.status == "failed" for s in validate_steps)
    later_steps = (
        db_session.query(JobStep)
        .filter(
            JobStep.job_id == job.id,
            JobStep.step_name.in_(["ILLUSTRATION", "LAYOUT", "AUDIO", "PUBLISH"]),
        )
        .all()
    )
    assert len(later_steps) == 0
    assert bus.events[job.id][-1].error_code == "VALIDATE_FAILED"


def test_create_job_idempotent(db_session, project):
    j1 = create_job(db_session, project.id, idempotency_key="k1")
    j2 = create_job(db_session, project.id, idempotency_key="k1")
    assert j1.id == j2.id
    j3 = create_job(db_session, project.id, idempotency_key="k2")
    assert j3.id != j1.id
    j4 = create_job(db_session, project.id)
    j5 = create_job(db_session, project.id)
    assert j4.id != j5.id


def test_is_valid_transition_table():
    assert is_valid_transition("QUEUED", "UNDERSTANDING") is True
    for a, b in zip(STEP_ORDER, STEP_ORDER[1:]):
        assert is_valid_transition(a, b) is True
    assert is_valid_transition("PUBLISH", "DONE") is True
    for s in STEP_ORDER:
        assert is_valid_transition(s, "FAILED") is True
    assert is_valid_transition("STORY", "UNDERSTANDING") is False
    assert is_valid_transition("UNDERSTANDING", "VALIDATE") is False
    assert is_valid_transition("DONE", "FAILED") is False
    assert is_valid_transition("FAILED", "UNDERSTANDING") is False
    assert is_valid_transition("QUEUED", "STORY") is False
