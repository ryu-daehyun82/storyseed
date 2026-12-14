import inspect
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.models import Base, Child, ChildLanguageSnapshot, User
from app.models.creation import Project, VoiceNote
from app.services import language_snapshot as ls
from app.services.privacy import delete_child_cascade
from app.workers import handlers

TEXT = "물이 뜨거워서 증발해요. 그래서 물이 없어져요. 그래서 수증기가 돼요. 그래서 구름이 돼요. 그리고 비가 와요."


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


class FakeStorage:
    def purge_original(self, key):
        return None


_SEQ = iter(range(1, 10_000))


def _bundle(db, transcript, nickname="핑핑", birth_year_month=date(2021, 3, 15), child=None):
    """user→child→project→voice 를 만든다. child 를 주면 그 아이 밑에 음성 메모만 하나 더 만든다."""
    if child is None:
        user = User(email=f"p{next(_SEQ)}@x.com", display_name="p")
        db.add(user)
        db.flush()
        child = Child(user_id=user.id, nickname=nickname, birth_year_month=birth_year_month)
        db.add(child)
        db.flush()
    project = Project(child_id=child.id, title_hint="t", target_page_count=3)
    db.add(project)
    db.flush()
    voice = VoiceNote(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="voice/v.webm",
        duration_seconds=3,
        transcript=transcript,
    )
    db.add(voice)
    db.flush()
    return child, voice


def test_age_months_from_birth():
    birth = date(2021, 3, 15)
    assert ls.age_months_from_birth(birth, date(2026, 10, 7)) == 66
    assert ls.age_months_from_birth(birth, date(2026, 3, 14)) == 59
    assert ls.age_months_from_birth(birth, date(2026, 3, 15)) == 60
    assert ls.age_months_from_birth(birth, date(2020, 1, 1)) == 0


def test_analyze_voice_note_creates_row(db_session):
    child, voice = _bundle(db_session, TEXT)
    snap = ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))

    assert snap is not None
    assert snap.register == "spontaneous"
    assert snap.age_months == 66
    assert snap.engine_version.startswith("lang_core/")

    record = snap.record
    assert isinstance(record["dimensions"]["coherence"], (int, float))
    for value in record["gates"].values():
        assert isinstance(value, str)
    assert record["age_comparison"]["mlu_w"]["band"] == "unknown"   # 자발화 밴드가 아직 없다

    events = record["events"]
    assert events
    for event in events:
        assert event["evidence_text"] == TEXT[event["pos_start"] : event["pos_end"]]

    count = db_session.query(ChildLanguageSnapshot).count()
    assert count == 1


def test_analyze_voice_note_idempotent(db_session):
    child, voice = _bundle(db_session, TEXT)
    first = ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))
    first_id = first.id

    second = ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))
    second_id = second.id

    assert second_id == first_id
    assert db_session.query(ChildLanguageSnapshot).count() == 1


def test_analyze_voice_note_empty_transcript(db_session):
    child, voice = _bundle(db_session, "   ")
    result = ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))
    assert result is None
    assert db_session.query(ChildLanguageSnapshot).count() == 0


def test_analyze_voice_note_flag_off(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "lang_snapshot_enabled", False)
    child, voice = _bundle(db_session, TEXT)
    result = ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))
    assert result is None
    assert db_session.query(ChildLanguageSnapshot).count() == 0


def test_recent_records_and_language_profile(db_session):
    child, voice1 = _bundle(db_session, TEXT)
    _, voice2 = _bundle(db_session, TEXT, child=child)

    ls.analyze_voice_note(db_session, child, voice1, today=date(2026, 10, 7))
    ls.analyze_voice_note(db_session, child, voice2, today=date(2026, 10, 7))

    recent = ls.recent_records(db_session, child.id, limit=10)
    assert len(recent) == 2
    assert set(recent[0].keys()) >= {
        "voice_note_id",
        "age_months",
        "register",
        "engine_version",
        "record",
    }
    # 같은 초에 만든 두 행의 순서는 정의되지 않으므로 집합으로만 본다
    assert {r["voice_note_id"] for r in recent} == {voice1.id, voice2.id}

    profile = ls.language_profile(db_session, child.id, limit=10)
    assert profile["n_samples"] == 2
    assert profile["dimensions"]["coherence"]["n"] == 2
    assert profile["child_ref"] == "chd_" + child.id[:8]
    assert "보호자" in profile["note"]


def test_delete_child_cascade_removes_snapshots(db_session):
    child, voice = _bundle(db_session, TEXT)
    ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))
    assert db_session.query(ChildLanguageSnapshot).count() == 1

    result = delete_child_cascade(db_session, FakeStorage(), child)
    assert result["language_snapshots"] == 1
    assert db_session.query(ChildLanguageSnapshot).count() == 0


def test_understanding_handler_has_snapshot_fn_kwarg():
    assert "snapshot_fn" in inspect.signature(handlers.understanding_handler).parameters
def test_typed_input_path_is_skipped(db_session):
    """타이핑 입력(s3_key_original 비어 있음)은 발화자를 모르므로 아동 샘플로 쓰지 않는다."""
    child, voice = _bundle(db_session, TEXT)
    voice.s3_key_original = ""
    db_session.flush()
    assert ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7)) is None
    assert db_session.query(ChildLanguageSnapshot).count() == 0


def test_snapshot_safely_keeps_outer_transaction(db_session):
    """스냅샷 flush 가 실패해도 바깥 트랜잭션은 커밋된다(세션이 롤백 대기에 빠지지 않는다)."""
    child, voice = _bundle(db_session, TEXT)
    ls.analyze_voice_note(db_session, child, voice, today=date(2026, 10, 7))

    def dup_insert(db, c, v):
        db.add(ChildLanguageSnapshot(child_id=c.id, voice_note_id=v.id, engine_version="x", record={}))
        db.flush()  # voice_note_id UNIQUE 위반

    assert ls.snapshot_safely(db_session, child, voice, dup_insert) is None
    voice.transcript = TEXT + " 끝."
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(VoiceNote, voice.id).transcript.endswith("끝.")
    assert db_session.query(ChildLanguageSnapshot).count() == 1


def test_snapshot_safely_swallows_analysis_error(db_session):
    child, voice = _bundle(db_session, TEXT)

    def boom(db, c, v):
        raise RuntimeError("boom")

    assert ls.snapshot_safely(db_session, child, voice, boom) is None
    db_session.commit()
