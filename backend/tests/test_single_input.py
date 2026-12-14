"""단일 입력 모드(그림만/음성만/무입력) 테스트 — CR-6 보수적 채움 검증."""

import asyncio
import os
import tempfile
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.db import get_db
from app.main import app
from app.models import Base, Child, ChildProfile, StoryBible, User, Character
from app.models.creation import Artwork, Project, VoiceNote
from app.models.ops import JobStep
from app.models.story import Book, Story
from app.workers.events import InMemoryEventBus
from app.workers.pipeline import STEP_HANDLERS, create_job, run_job
from tests.test_handlers import FakeStorage, _png_bytes, wire_fakes

# API 테스트용 임시 SQLite 파일 DB 경로 (테스트 전에 삭제)
_API_DB_PATH = os.path.join(tempfile.gettempdir(), "test_single_input_api.db")
if os.path.exists(_API_DB_PATH):
    os.remove(_API_DB_PATH)


@pytest.fixture
def db_session():
    """인메모리 SQLite 세션을 생성하고 스키마를 만든 후, 테스트 후 정리한다."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture(autouse=True)
def restore_handlers():
    """STEP_HANDLERS를 테스트 후 원래 상태로 복원한다."""
    snapshot = dict(STEP_HANDLERS)
    yield
    STEP_HANDLERS.clear()
    STEP_HANDLERS.update(snapshot)


def make_world(db, *, with_artwork: bool, with_voice: bool):
    """테스트용 프로젝트와 가짜 스토리지를 만든다."""
    user = User(email=f"si_{with_artwork}_{with_voice}@test.com", display_name="p")
    db.add(user)
    db.flush()

    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db.add(child)
    db.flush()

    profile = ChildProfile(
        child_id=child.id, approval_mode=True, tts_voice_pref="warm_female", language="ko"
    )
    db.add(profile)
    db.flush()

    bible = StoryBible(child_id=child.id, version=1)
    db.add(bible)
    db.flush()

    character = Character(
        story_bible_id=bible.id,
        name="핑핑",
        kind="creature",
        canonical_desc={"immutable": {"species": "공룡", "color": "보라색"}, "mutable": {"likes": "딸기"}},
        status="active",
    )
    db.add(character)
    db.flush()

    project = Project(child_id=child.id, title_hint="핑핑", target_page_count=3)
    db.add(project)
    db.flush()

    storage = FakeStorage()

    if with_artwork:
        storage.put_original("originals/a.png", _png_bytes((255, 0, 0)), "image/png")
        storage.put_derived("derived/a_norm.png", _png_bytes((0, 255, 0)), "image/png")
        artwork = Artwork(
            project_id=project.id,
            child_id=child.id,
            s3_key_original="originals/a.png",
            s3_key_normalized="derived/a_norm.png",
            content_hash="h1",
            width=64,
            height=64,
        )
        db.add(artwork)
        db.flush()

    if with_voice:
        storage.put_original("voice/v.webm", b"fake-webm", "audio/webm")
        voice = VoiceNote(
            project_id=project.id,
            child_id=child.id,
            s3_key_original="voice/v.webm",
            duration_seconds=3,
            transcript=None,
        )
        db.add(voice)
        db.flush()

    db.commit()
    return project, storage


def _story_context(db, job_id):
    """완료된 STORY 단계의 story_context를 가져온다."""
    step = (
        db.query(JobStep)
        .filter(JobStep.job_id == job_id, JobStep.step_name == "STORY", JobStep.status == "done")
        .first()
    )
    assert step is not None, "STORY 단계가 done 상태가 아님"
    return step.output_ref["story_context"]


def test_artwork_only_completes(db_session):
    """그림만 있을 때 파이프라인이 DONE으로 끝나고 원화 페이지가 포함된다."""
    project, storage = make_world(db_session, with_artwork=True, with_voice=False)
    wire_fakes(storage)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    assert result.status == "DONE", f"상태가 DONE이 아님: {result.status}"

    story = db_session.query(Story).filter(Story.project_id == project.id).first()
    assert story is not None, "Story가 생성되지 않음"

    book = db_session.query(Book).filter(Book.project_id == project.id).first()
    assert book is not None, "Book이 생성되지 않음"
    assert book.page_count == 4, f"page_count는 4여야 함 (원화 포함), got {book.page_count}"

    sctx = _story_context(db_session, job.id)
    crs = sctx["assembly_meta"]["conflict_resolutions"]
    assert any(c["rule"] == "CR-6" and c["decision"] == "inferred_from_artwork" for c in crs), \
        "CR-6 inferred_from_artwork 규칙이 없음"
    assert sctx["speech_intent"] is None, "음성 입력 없으면 speech_intent는 None이어야 함"


def test_voice_only_completes(db_session):
    """음성만 있을 때 파이프라인이 DONE으로 끝나고 원화 페이지가 없다."""
    project, storage = make_world(db_session, with_artwork=False, with_voice=True)
    wire_fakes(storage)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    assert result.status == "DONE", f"상태가 DONE이 아님: {result.status}"

    story = db_session.query(Story).filter(Story.project_id == project.id).first()
    assert story is not None, "Story가 생성되지 않음"

    book = db_session.query(Book).filter(Book.project_id == project.id).first()
    assert book is not None, "Book이 생성되지 않음"
    assert book.page_count == 3, f"page_count는 3이어야 함 (원화 없음), got {book.page_count}"

    sctx = _story_context(db_session, job.id)
    assert sctx["artwork_analysis"]["style_fingerprint"]["medium"] == "watercolor", \
        "기본 스타일은 watercolor여야 함"
    crs = sctx["assembly_meta"]["conflict_resolutions"]
    assert any(c["rule"] == "CR-6" and c["decision"] == "inferred_from_speech" for c in crs), \
        "CR-6 inferred_from_speech 규칙이 없음"
    assert sctx["speech_intent"] is not None, "음성 입력 있으면 speech_intent가 있어야 함"


def test_no_input_fails_input_missing(db_session):
    """입력이 없으면 INPUT_MISSING 에러로 실패하고 재시도하지 않는다."""
    project, storage = make_world(db_session, with_artwork=False, with_voice=False)
    wire_fakes(storage)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))

    assert result.status == "FAILED", f"상태가 FAILED가 아님: {result.status}"
    assert result.error_code == "INPUT_MISSING", f"error_code는 INPUT_MISSING이어야 함: {result.error_code}"

    # 재시도 없이 UNDERSTANDING 단계 1회만 실행되어야 함
    understanding_steps = (
        db_session.query(JobStep)
        .filter(JobStep.job_id == job.id, JobStep.step_name == "UNDERSTANDING")
        .count()
    )
    assert understanding_steps == 1, "UNDERSTANDING 단계는 1회만 실행되어야 함"


def test_jobs_api_422_without_inputs():
    """API에서 입력이 없는 프로젝트에 작업 생성 시 422를 반환한다."""
    # 임시 SQLite 파일 DB로 실제 앱 의존성 오버라이드
    engine = create_engine(f"sqlite:///{_API_DB_PATH}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    try:
        # 회원가입
        register_resp = client.post(
            "/api/v1/auth/register",
            json={
                "email": "si_api@test.com",
                "password": "password123",
                "display_name": "Parent",
                "consent_child_data": True,
            },
        )
        assert register_resp.status_code == 200 or register_resp.status_code == 201, f"회원가입 실패: {register_resp.text}"

        # 로그인
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": "si_api@test.com", "password": "password123"},
        )
        assert login_resp.status_code == 200, f"로그인 실패: {login_resp.text}"
        token = login_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 자녀 생성
        child_resp = client.post(
            "/api/v1/children",
            json={"nickname": "Kiddo", "birth_year_month": "2019-05-01"},
            headers=headers,
        )
        assert child_resp.status_code == 200 or child_resp.status_code == 201, f"자녀 생성 실패: {child_resp.text}"
        child_id = child_resp.json()["id"]

        # 프로젝트 생성 (입력 없음)
        project_resp = client.post(
            f"/api/v1/children/{child_id}/projects/",
            json={"title_hint": None},
            headers=headers,
        )
        assert project_resp.status_code == 200 or project_resp.status_code == 201, f"프로젝트 생성 실패: {project_resp.text}"
        project_id = project_resp.json()["id"]

        # 작업 생성 → 422 기대
        jobs_resp = client.post(
            f"/api/v1/projects/{project_id}/jobs",
            json={},
            headers=headers,
        )
        assert jobs_resp.status_code == 422, f"상태 코드 422가 아님: {jobs_resp.status_code}"
        assert "그림이나 이야기" in jobs_resp.json()["detail"], "에러 메시지가 기대와 다름"

    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        # 정리 (다음 테스트 실행 시 새로 생성하도록)
        if os.path.exists(_API_DB_PATH):
            os.remove(_API_DB_PATH)
