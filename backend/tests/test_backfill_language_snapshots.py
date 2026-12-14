import importlib.util
import pathlib
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, ChildLanguageSnapshot, Project, VoiceNote

spec = importlib.util.spec_from_file_location(
    "bf",
    pathlib.Path(__file__).resolve().parents[1] / "scripts" / "backfill_language_snapshots.py",
)
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)

TEXT = "물이 뜨거워서 증발해요. 그래서 물이 없어져요. 그래서 수증기가 돼요. 그래서 구름이 돼요. 그리고 비가 와요."


def _make_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(db):
    user = User(email="seed@example.com", display_name="seed")
    db.add(user)
    db.flush()

    child = Child(user_id=user.id, nickname="핑핑", birth_year_month=date(2021, 3, 15))
    db.add(child)
    db.flush()

    project = Project(child_id=child.id, title_hint="t", target_page_count=3)
    db.add(project)
    db.flush()

    a = VoiceNote(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="audio/a.m4a",
        duration_seconds=3,
        transcript=TEXT,
    )
    b = VoiceNote(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="",
        duration_seconds=3,
        transcript=TEXT,
    )
    c = VoiceNote(
        project_id=project.id,
        child_id=child.id,
        s3_key_original="audio/c.m4a",
        duration_seconds=3,
        transcript=None,
    )
    db.add_all([a, b, c])
    db.commit()
    return child, a, b, c


def test_candidates_only_audio_with_transcript():
    db = _make_session()
    _, a, _, _ = _seed(db)

    pairs = bf.candidates(db)
    assert [voice.id for _, voice in pairs] == [a.id]

    result = bf.backfill(db, apply=False)
    assert result == {"candidates": 1, "created": 0, "skipped": 0}
    assert db.query(ChildLanguageSnapshot).count() == 0


def test_backfill_apply_creates_snapshot_and_is_idempotent():
    db = _make_session()
    _seed(db)

    result = bf.backfill(db, apply=True)
    assert result["candidates"] == 1
    assert result["created"] == 1
    assert db.query(ChildLanguageSnapshot).count() == 1

    again = bf.backfill(db, apply=True)
    assert again["candidates"] == 0
    assert db.query(ChildLanguageSnapshot).count() == 1


def test_band_report_counts_commit_axis():
    db = _make_session()
    _seed(db)
    bf.backfill(db, apply=True)

    report = bf.band_report(db)
    assert report["total"] == 1

    snapshot = db.query(ChildLanguageSnapshot).one()
    expected_bucket = f"{(snapshot.age_months // 12) * 12}-{(snapshot.age_months // 12) * 12 + 11}"
    assert list(report["by_age_bucket"].keys()) == [expected_bucket]
    assert report["by_age_bucket"][expected_bucket] == 1
    assert report["commit_counts"]["sentence_structure"] == 1
    assert "note" in report
