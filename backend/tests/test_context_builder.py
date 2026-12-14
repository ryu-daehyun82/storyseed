from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import pytest

from app.engines.context_builder import (
    age_from_birth,
    dev_stage,
    vocab_level_for_age,
    resolve_conflicts,
    decide_expansion_level,
    build_story_context,
    summarize_for_prompt,
    StoryContext,
)
from app.engines.image_understanding import ArtworkAnalysis
from app.engines.speech_understanding import SpeechIntent
from app.models import Base, Child, ChildProfile, Project, Series, Book
from app.services import bible_service


def make_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)()


@pytest.fixture
def db():
    session = make_session()
    yield session
    session.close()


def make_child(db, birth=date(2020, 1, 1), education_goals=None, banned_topics=None, safety_level="standard"):
    child = Child(user_id="u-test", nickname="키도", birth_year_month=birth)
    db.add(child)
    db.commit()
    db.refresh(child)
    profile = ChildProfile(
        child_id=child.id,
        education_goals=education_goals or [],
        safety_level=safety_level,
        banned_topics=banned_topics or [],
        approval_mode=True,
        language="ko",
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return child, profile


def make_project(db, child, series_id=None, options=None):
    p = Project(
        child_id=child.id,
        series_id=series_id,
        status="draft",
        target_page_count=12,
        options=options or {},
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def basic_art(**kw):
    defaults = {
        "objects": [{"label": "공룡", "confidence": 0.8}],
        "colors": ["보라색"],
        "mood": "밝고 활기참",
        "scene_guess": "들판",
        "style_fingerprint": {},
        "safety_flags": [],
    }
    defaults.update(kw)
    return ArtworkAnalysis(**defaults)


def test_age_and_stage_derivation():
    age = age_from_birth(date(2020, 1, 1), date(2026, 6, 1))
    assert age == 6
    assert dev_stage(6) == "B"
    assert dev_stage(4) == "A"
    assert dev_stage(9) == "C"
    assert vocab_level_for_age(6) == 3


def test_build_normal_assembly(db):
    child, profile = make_child(db, birth=date(2020, 1, 1))
    project = make_project(db, child)

    art = basic_art()
    speech = SpeechIntent(
        cleaned_text="공룡이 들판에서 놀았어",
        intent="이야기",
        key_elements=["공룡"],
        emotion="joy",
        confidence=0.9,
    )

    ctx = build_story_context(
        db,
        project=project,
        child=child,
        profile=profile,
        artwork_analysis=art,
        speech_intent=speech,
    )

    assert ctx.context_id
    assert ctx.child["age_years"] == age_from_birth(date(2020, 1, 1))
    assert ctx.child["dev_stage"] in {"A", "B", "C"}
    assert 1 <= ctx.child["vocab_level"] <= 5
    assert ctx.artwork_analysis["palette"] == ["보라색"]
    assert ctx.speech_intent["transcript_cleaned"] == "공룡이 들판에서 놀았어"
    assert ctx.series_context["is_series"] is False
    assert ctx.series_context["volume_number"] == 1
    assert ctx.series_context["series_id"] is None
    assert 1 <= ctx.creativity_knobs["expansion_level"] <= 5
    assert ctx.creativity_knobs["target_page_count"] == 12
    assert ctx.assembly_meta["builder_version"]
    ctx_dict = ctx.to_dict()
    assert "child" in ctx_dict
    assert "artwork_analysis" in ctx_dict
    assert "creativity_knobs" in ctx_dict
    assert ctx.requires_parent_review is False


def test_cr1_child_speech_wins_with_creative_justification(db):
    child, profile = make_child(db, birth=date(2020, 1, 1))

    speech = SpeechIntent(
        cleaned_text="핑핑이가 하늘을 날았어",
        intent="사건",
        key_elements=["핑핑", "하늘을 날았어"],
        emotion="joy",
        confidence=0.9,
    )
    art = basic_art()

    resolved, logs = resolve_conflicts(
        speech=speech,
        art=art,
        parent={"banned_topics": []},
    )

    assert "하늘을 날았어" in resolved["key_elements"]
    assert resolved["creative_justification_hints"]

    cr1_logs = [log for log in logs if log.get("rule") == "CR-1"]
    assert cr1_logs
    assert any(log.get("decision") == "child_speech_kept" for log in cr1_logs)
    assert any("하늘을 날았어" in log.get("note", "") for log in cr1_logs)


def test_cr3_safety_banned_and_flags(db):
    child, profile = make_child(
        db, birth=date(2020, 1, 1), banned_topics=["천둥"]
    )
    project = make_project(db, child)

    speech = SpeechIntent(
        cleaned_text="공룡과 천둥 번개",
        intent="이야기",
        key_elements=["공룡", "천둥 번개"],
        emotion="joy",
        confidence=0.9,
    )
    art = basic_art(safety_flags=["scary_content"])

    ctx = build_story_context(
        db,
        project=project,
        child=child,
        profile=profile,
        artwork_analysis=art,
        speech_intent=speech,
    )

    assert "천둥 번개" not in ctx.speech_intent["key_elements"]
    assert "공룡" in ctx.speech_intent["key_elements"]
    assert "천둥 번개" in ctx.assembly_meta.get("dropped_inputs", [])
    assert ctx.requires_parent_review is True
    crs = ctx.assembly_meta["conflict_resolutions"]
    assert any(log.get("rule") == "CR-3" and log.get("decision") == "excluded_by_parent_safety" for log in crs)
    assert any(log.get("rule") == "CR-3" and log.get("decision") == "parent_review_required" for log in crs)


def test_education_goals_injection(db):
    child, profile = make_child(
        db,
        birth=date(2020, 1, 1),
        education_goals=["sharing", "courage", "honesty"],
    )
    project = make_project(db, child)

    art = basic_art()
    speech = SpeechIntent(
        cleaned_text="공룡이 친구와 놀았어",
        intent="이야기",
        key_elements=["공룡"],
        emotion="joy",
        confidence=0.9,
    )

    ctx = build_story_context(
        db,
        project=project,
        child=child,
        profile=profile,
        artwork_analysis=art,
        speech_intent=speech,
    )

    assert ctx.parent_settings["education_tags"] == ["sharing", "courage"]
    assert len(ctx.parent_settings["education_tags"]) <= 2

    summary = summarize_for_prompt(ctx)
    assert "교육목표" in summary


def test_summarize_length_and_characters(db):
    child, profile = make_child(db, birth=date(2020, 1, 1))

    bible = bible_service.get_or_create_bible(db, child.id)
    bible_service.create_character(
        db,
        bible,
        name="핑핑",
        kind="공룡",
        immutable={"species": "공룡", "color": "보라색"},
        mutable={"likes": "딸기"},
    )

    project = make_project(db, child)
    art = basic_art()
    speech = SpeechIntent(
        cleaned_text="핑핑이 나타났어",
        intent="이야기",
        key_elements=["핑핑"],
        emotion="joy",
        confidence=0.9,
    )

    ctx = build_story_context(
        db,
        project=project,
        child=child,
        profile=profile,
        artwork_analysis=art,
        speech_intent=speech,
    )

    s = summarize_for_prompt(ctx, max_chars=500)
    assert len(s) <= 500
    assert "핑핑" in s

    s_default = summarize_for_prompt(ctx)
    assert "핑핑" in s_default


def test_series_inherit_snapshot(db):
    child, profile = make_child(db, birth=date(2020, 1, 1))

    bible = bible_service.get_or_create_bible(db, child.id)
    pinping = bible_service.create_character(
        db,
        bible,
        name="핑핑",
        kind="공룡",
        immutable={"species": "공룡", "color": "보라색"},
        mutable={"likes": "딸기"},
    )

    snap = bible_service.snapshot_bible(db, bible)

    series = Series(child_id=child.id, title="시리즈")
    db.add(series)
    db.commit()
    db.refresh(series)

    project1 = make_project(db, child, series_id=series.id)
    book1 = Book(
        project_id=project1.id,
        child_id=child.id,
        series_id=series.id,
        series_no=1,
        title="1권",
        cover_s3_key="covers/x.png",
        page_count=12,
        status="review",
        bible_snapshot_version=snap.version,
    )
    db.add(book1)
    db.commit()

    bible_service.update_character_mutable(db, pinping, {"likes": "수박"})

    project2 = make_project(db, child, series_id=series.id)

    art = basic_art()
    speech = SpeechIntent(
        cleaned_text="핑핑이가 나타났어",
        intent="이야기",
        key_elements=["핑핑"],
        emotion="joy",
        confidence=0.9,
    )

    ctx = build_story_context(
        db,
        project=project2,
        child=child,
        profile=profile,
        artwork_analysis=art,
        speech_intent=speech,
    )

    assert ctx.series_context["is_series"] is True
    assert ctx.series_context["volume_number"] == 2

    characters = ctx.story_bible_refs.get("characters", [])
    assert characters
    pinping_ref = next((ch for ch in characters if ch.get("name") == "핑핑"), None)
    assert pinping_ref
    assert "딸기" in pinping_ref.get("summary_for_llm", "")
    assert "수박" not in pinping_ref.get("summary_for_llm", "")
