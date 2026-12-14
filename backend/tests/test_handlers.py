import asyncio
import io
from datetime import date
from functools import partial

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, ChildProfile, StoryBible, Character
from app.models.creation import Project, Artwork, VoiceNote
from app.models.story import Story, StoryPage, Illustration, AudioTrack, Book
from app.workers.pipeline import STEP_HANDLERS, register_handler, create_job, run_job
from app.workers.events import InMemoryEventBus
from app.workers import handlers
from app.engines.image_understanding import ArtworkAnalysis
from app.engines.speech_understanding import SpeechIntent
from app.engines.llm_router import LLMResult
from app.engines.story_engine import StoryDraft
from app.engines.validator import ValidationReport


def _png_bytes(color=(200, 120, 255)):
    img = Image.new("RGB", (64, 64), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeStorage:
    def __init__(self):
        self.store = {}

    def put_original(self, key, data, content_type):
        self.store[key] = data
        return key

    def put_derived(self, key, data, content_type):
        self.store[key] = data
        return key

    def get_bytes(self, key):
        return self.store[key]

    def presigned_get_url(self, key, expires_seconds=600):
        return f"http://fake/{key}"


def _res():
    return LLMResult(text="", model="fake", tokens_in=1, tokens_out=1, cost_usd=0.001, latency_ms=1)


async def fake_understand_artwork(db, image_bytes):
    return (ArtworkAnalysis(objects=[{"label": "보라 공룡", "color": "보라"}], colors=["보라"], mood="기쁨", scene_guess="풀밭", style_fingerprint={"medium": "crayon"}, safety_flags=[]), _res())


async def fake_transcribe(audio_bytes, filename, character_names):
    return {"text": "핑핑이가 딸기를 먹었어요", "language": "ko", "duration": 3.0, "confidence": 0.9}


async def fake_understand_speech(db, router, transcript, child_age, character_names):
    return (SpeechIntent(cleaned_text="핑핑이가 딸기를 먹었어요", intent="tell_story", key_elements=["핑핑", "딸기"], emotion="기쁨", confidence=0.9), _res())


async def fake_generate_story(db, router, sctx, *, child_nickname):
    pages = [
        {
            "page_no": i,
            "text": f"핑핑이 이야기 {i}",
            "narrative_beat": "기",
            "illustration_note": {"description": f"장면 {i}"},
            "emotion_tags": ["기쁨"],
            "child_quote_used": None,
        }
        for i in (1, 2, 3)
    ]
    return (StoryDraft(title="핑핑과 딸기", logline="핑핑이 딸기를 만난다", pages=pages), _res())


async def fake_validate_and_fix(db, router, draft, ctx, *, grade, max_rewrites=2, on_violation=None, child_nickname=""):
    return (draft, ValidationReport(passed=True, violations=[], axis_scores={"safety": 5}, raw={"verdict": "pass"}), 0)


async def fake_gen(prompt, *, size="1024x1024", quality="low"):
    return _png_bytes()


async def fake_enhance(db, storage, artwork, *, child_id, budget, style_fp=None, character_hints=None):
    """원화 보정 페이크 — 실제 이미지 API를 부르지 않는다."""
    key = f"derived/{child_id}/artworks/{artwork.id}/enhanced.png"
    storage.put_derived(key, _png_bytes(), "image/png")
    understanding = dict(artwork.understanding or {})
    understanding["enhanced_key"] = key
    artwork.understanding = understanding
    db.add(artwork)
    db.flush()
    return key


async def fake_sheet_from_artwork(db, storage, character, artwork, *, child_id, budget):
    """원화 기반 캐릭터 시트 페이크 — front 1장만 만든다."""
    key = f"derived/{child_id}/sheets/{character.id}/front.png"
    storage.put_derived(key, _png_bytes(), "image/png")
    keys = list(character.ref_image_s3_keys or [])
    if key not in keys:
        keys.append(key)
    character.ref_image_s3_keys = keys
    db.add(character)
    db.flush()
    return keys


async def fake_synth(text, voice_preset, speed):
    return b"fake-mp3-bytes"


@pytest.fixture
def db_session():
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
    snapshot = dict(STEP_HANDLERS)
    yield
    STEP_HANDLERS.clear()
    STEP_HANDLERS.update(snapshot)


def make_world(db, approval_mode=True):
    user = User(email=f"t{approval_mode}_{date.today().isoformat()}@test.com", display_name="p")
    db.add(user)
    db.flush()

    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db.add(child)
    db.flush()

    profile = ChildProfile(child_id=child.id, approval_mode=approval_mode, tts_voice_pref="warm_female", language="ko")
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


def wire_fakes(storage):
    register_handler("UNDERSTANDING", partial(
        handlers.understanding_handler,
        storage=storage,
        understand_artwork_fn=fake_understand_artwork,
        transcribe_fn=fake_transcribe,
        understand_speech_fn=fake_understand_speech,
        enhance_fn=fake_enhance,
    ))
    register_handler("STORY", partial(handlers.story_handler, generate_story_fn=fake_generate_story))
    register_handler("VALIDATE", partial(handlers.validate_handler, validate_and_fix_fn=fake_validate_and_fix))
    register_handler("ILLUSTRATION", partial(
        handlers.illustration_handler,
        storage=storage,
        gen_fn=fake_gen,
        sheet_from_artwork_fn=fake_sheet_from_artwork,
    ))
    register_handler("LAYOUT", partial(handlers.layout_handler, storage=storage))
    register_handler("AUDIO", partial(handlers.audio_handler, storage=storage, synth_fn=fake_synth))
    register_handler("PUBLISH", handlers.publish_handler)


def test_full_pipeline_review_mode(db_session):
    project, storage = make_world(db_session, approval_mode=True)
    wire_fakes(storage)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))
    assert result.status == "DONE"

    story = db_session.query(Story).filter(Story.project_id == project.id).first()
    assert story is not None
    assert story.validator_passed is True
    assert story.rewrite_count == 0
    assert story.title == "핑핑과 딸기"

    pages = db_session.query(StoryPage).filter(StoryPage.story_id == story.id).all()
    assert len(pages) == 3

    illustrations = db_session.query(Illustration).join(StoryPage).filter(StoryPage.story_id == story.id).all()
    assert len(illustrations) == 3
    assert all(ill.is_current for ill in illustrations)

    bible = db_session.query(StoryBible).filter(StoryBible.child_id == project.child_id).first()
    character = db_session.query(Character).filter(Character.story_bible_id == bible.id, Character.name == "핑핑").first()
    db_session.refresh(character)
    assert character.ref_image_s3_keys is not None
    # 원화가 있으면 아이 그림 기반 front 시트 1장 (텍스트 3종 시트 대신)
    assert len(character.ref_image_s3_keys) == 1
    assert character.ref_image_s3_keys[0].endswith("/front.png")

    audio_tracks = db_session.query(AudioTrack).join(StoryPage).filter(StoryPage.story_id == story.id).all()
    assert len(audio_tracks) == 3

    book = db_session.query(Book).filter(Book.project_id == project.id).first()
    assert book.status == "review"
    assert book.page_count == 4
    assert book.bible_snapshot_version is not None

    db_session.refresh(project)
    assert project.status == "review"

    voice = db_session.query(VoiceNote).filter(VoiceNote.project_id == project.id).first()
    assert voice.transcript == "핑핑이가 딸기를 먹었어요"

    db_session.refresh(job)
    assert job.total_cost_usd > 0


def test_full_pipeline_published_mode(db_session):
    project, storage = make_world(db_session, approval_mode=False)
    wire_fakes(storage)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))
    assert result.status == "DONE"

    book = db_session.query(Book).filter(Book.project_id == project.id).first()
    assert book.status == "published"
    assert book.published_at is not None

    db_session.refresh(project)
    assert project.status == "published"


def test_understanding_without_artwork_fails(db_session):
    user = User(email=f"fail_{date.today().isoformat()}@test.com", display_name="p")
    db_session.add(user)
    db_session.flush()

    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db_session.add(child)
    db_session.flush()

    profile = ChildProfile(child_id=child.id, approval_mode=True, tts_voice_pref="warm_female", language="ko")
    db_session.add(profile)
    db_session.flush()

    bible = StoryBible(child_id=child.id, version=1)
    db_session.add(bible)
    db_session.flush()

    character = Character(
        story_bible_id=bible.id,
        name="핑핑",
        kind="creature",
        canonical_desc={"immutable": {"species": "공룡", "color": "보라색"}, "mutable": {"likes": "딸기"}},
        status="active",
    )
    db_session.add(character)
    db_session.flush()

    project = Project(child_id=child.id, title_hint="핑핑", target_page_count=3)
    db_session.add(project)
    db_session.flush()
    db_session.commit()

    storage = FakeStorage()
    wire_fakes(storage)

    job = create_job(db_session, project.id)
    result = asyncio.run(run_job(db_session, job.id, InMemoryEventBus()))
    assert result.status == "FAILED"
    assert result.error_code == "INPUT_MISSING"
