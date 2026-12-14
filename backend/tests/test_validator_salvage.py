"""검증 단계 살리기(salvage) 및 안전 차단 통합 테스트.

검증 실패 시 이야기를 폐기하지 않고 부모 검토로 넘기는 동작과,
안전 중대 위반 시 파이프라인을 차단하는 동작을 검증합니다.
"""

import asyncio
from functools import partial

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.validator import ValidationFailedError, ValidationReport
from app.models import Base
from app.models.ops import SafetyLog
from app.models.story import Story, StoryPage, Book
from app.workers import handlers
from app.workers.events import InMemoryEventBus
from app.workers.pipeline import STEP_HANDLERS, register_handler, create_job, run_job
from tests.test_handlers import make_world, wire_fakes


@pytest.fixture
def db_session():
    """인메모리 SQLite 데이터베이스 세션 생성."""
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
    """각 테스트 후 핸들러 상태 복원."""
    snapshot = dict(STEP_HANDLERS)
    yield
    STEP_HANDLERS.clear()
    STEP_HANDLERS.update(snapshot)


async def fake_validate_fails_narrative(db, router, draft, ctx, *, grade, max_rewrites=2, on_violation=None, child_nickname=""):
    """내러티브·연령 적합성 축 불합격을 시뮬레이션(안전 축은 정상)."""
    raise ValidationFailedError(
        "수정 2회 후에도 불합격",
        ValidationReport(
            passed=False,
            violations=[
                {
                    "axis": "narrative",
                    "rule": "llm_judge",
                    "severity": "major",
                    "page_no": 2,
                    "quote": "갑자기 끝났다",
                    "reason": "결말 인과 부족",
                    "fix_suggestion": "결말을 인과로 연결",
                },
                {
                    "axis": "age_fit",
                    "rule": "llm_judge",
                    "severity": "major",
                    "page_no": 1,
                    "quote": "형이상학적",
                    "reason": "어려운 낱말",
                    "fix_suggestion": "쉬운 말로",
                },
            ],
            axis_scores={"safety": 5, "age_fit": 2, "bible": 4, "narrative": 2},
            raw={"verdict": "fail"},
        ),
        draft=draft,
    )


async def fake_validate_fails_safety(db, router, draft, ctx, *, grade, max_rewrites=2, on_violation=None, child_nickname=""):
    """안전 축 critical 위반(금칙어)을 시뮬레이션."""
    raise ValidationFailedError(
        "안전 중대 위반",
        ValidationReport(
            passed=False,
            violations=[
                {
                    "axis": "safety",
                    "rule": "banned_word:죽어",
                    "severity": "critical",
                    "page_no": 1,
                    "detail": "금칙어 '죽어' 발견",
                },
            ],
            axis_scores={"safety": 1, "age_fit": 4, "bible": 4, "narrative": 4},
            raw={"verdict": "fail"},
        ),
        draft=draft,
    )


def wire_failing_validate(storage, validate_fn):
    """전 단계 fake를 배선한 뒤 VALIDATE만 실패 검증기로 교체."""
    wire_fakes(storage)
    register_handler(
        "VALIDATE",
        partial(handlers.validate_handler, validate_and_fix_fn=validate_fn),
    )


def test_salvage_general_failure_completes_as_review(db_session):
    """안전 외 축 불합격은 폐기하지 않고 부모 검토(review)로 완주한다.

    approval_mode=False(원래라면 자동 published)여도 구제된 책은 review가 된다.
    """
    project, storage = make_world(db_session, approval_mode=False)
    wire_failing_validate(storage, fake_validate_fails_narrative)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    assert result.status == "DONE"

    # 이야기와 페이지가 폐기되지 않고 저장됨
    story = db_session.query(Story).filter_by(project_id=project.id).first()
    assert story is not None
    assert story.validator_passed is False

    story_pages = db_session.query(StoryPage).filter_by(story_id=story.id).all()
    assert len(story_pages) == 3

    # 책이 강제로 review 상태
    book = db_session.query(Book).filter_by(project_id=project.id).first()
    assert book is not None
    assert book.status == "review"
    assert book.published_at is None

    # 불합격 사유가 구조화되어 기록됨
    db_session.refresh(job)
    assert job.error_detail["salvaged"] is True
    assert job.error_detail["step"] == "VALIDATE"
    assert len(job.error_detail["violations"]) == 2

    violation_axes = {v["axis"] for v in job.error_detail["violations"]}
    assert "narrative" in violation_axes
    assert "age_fit" in violation_axes
    assert job.error_detail["axis_scores"]["narrative"] == 2

    # 안전 차단이 아니므로 job은 실패가 아니다
    assert job.error_code is None


def test_safety_critical_blocks(db_session):
    """안전 축 critical 위반은 구제 없이 즉시 중단한다."""
    project, storage = make_world(db_session, approval_mode=True)
    wire_failing_validate(storage, fake_validate_fails_safety)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    assert result.status == "FAILED"
    assert result.error_code == "SAFETY_BLOCKED"

    # 위반 상세가 error_detail에 구조화 기록됨
    violation = result.error_detail["detail"]["violations"][0]
    assert violation["axis"] == "safety"
    assert violation["severity"] == "critical"

    # 파이프라인이 중단되었으므로 책이 없다
    book = db_session.query(Book).filter_by(project_id=project.id).first()
    assert book is None

    assert result.error_detail["step"] == "VALIDATE"


def test_safety_logs_written_on_salvage(db_session):
    """구제 경로에서 위반마다 safety_logs가 기록된다."""
    project, storage = make_world(db_session, approval_mode=True)
    wire_failing_validate(storage, fake_validate_fails_narrative)

    job = create_job(db_session, project.id)
    asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    logs = db_session.query(SafetyLog).filter_by(job_id=job.id).all()
    assert len(logs) == 2

    for log in logs:
        assert log.stage == "story_draft"
        assert log.action == "parent_review"
        assert log.job_id == job.id


def test_safety_logs_written_on_block(db_session):
    """차단 경로에서도 safety_logs가 기록된다."""
    project, storage = make_world(db_session, approval_mode=True)
    wire_failing_validate(storage, fake_validate_fails_safety)

    job = create_job(db_session, project.id)
    asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    logs = db_session.query(SafetyLog).filter_by(job_id=job.id).all()
    assert len(logs) == 1

    log = logs[0]
    assert log.stage == "story_draft"
    assert log.action == "block"
    assert log.severity == "critical"
