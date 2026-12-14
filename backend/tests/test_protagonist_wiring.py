"""주인공 자동 선정 엔진의 파이프라인 배선 테스트 (실 API 호출 0)."""

import asyncio
import io
import uuid
from datetime import date

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, ChildProfile, StoryBible, Character
from app.models.creation import Project, Artwork, VoiceNote
from app.workers import handlers
from app.workers.pipeline import create_job
from app.engines.image_understanding import ArtworkAnalysis
from app.engines.speech_understanding import SpeechIntent
from app.engines.llm_router import LLMResult, LLMRouter, MockAdapter
from app.engines.context_builder import StoryContext, summarize_for_prompt


def _png_bytes():
    img = Image.new("RGB", (64, 64), color="red")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeStorage:
    """메모리 기반 스토리지 페이크."""

    def __init__(self):
        self.data = {}

    def put_original(self, key, data, content_type):
        self.data[key] = data

    def put_derived(self, key, data, content_type):
        self.data[key] = data

    def get_bytes(self, key):
        return self.data.get(key, b"")

    def presigned_get_url(self, key, expires_seconds=600):
        return f"http://fake/{key}"


def _res():
    return LLMResult(text="", model="fake", tokens_in=1, tokens_out=1, cost_usd=0.001, latency_ms=1)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


def make_world(db, *, transcript=None, bible_chars=None):
    """아동·프로젝트·원화(+선택적 음성/Bible 캐릭터)를 갖춘 테스트 월드를 만든다."""
    user = User(email=f"p_{uuid.uuid4().hex[:8]}@test.com", display_name="p")
    db.add(user)
    db.flush()
    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db.add(child)
    db.flush()
    profile = ChildProfile(child_id=child.id, approval_mode=True, language="ko")
    db.add(profile)
    db.flush()
    bible = StoryBible(child_id=child.id, version=1)
    db.add(bible)
    db.flush()
    if bible_chars:
        for bc in bible_chars:
            char = Character(
                story_bible_id=bible.id,
                name=bc["name"],
                kind=bc["kind"],
                canonical_desc={"immutable": bc.get("immutable", {}), "mutable": bc.get("mutable", {})},
                status="active",
            )
            db.add(char)
        db.flush()
    project = Project(child_id=child.id, title_hint="t", target_page_count=3)
    db.add(project)
    db.flush()
    storage = FakeStorage()
    storage.put_original("originals/a.png", _png_bytes(), "image/png")
    storage.put_derived("derived/a_norm.png", _png_bytes(), "image/png")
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
    if transcript is not None:
        voice = VoiceNote(
            project_id=project.id,
            child_id=child.id,
            s3_key_original="voice/v.webm",
            duration_seconds=3,
            transcript=transcript,
        )
        db.add(voice)
        db.flush()
    db.commit()
    return project, child, storage


def _fake_understand(objects):
    """그림 분석 페이크 — 주어진 objects를 그대로 돌려준다."""
    async def understand(db, image_bytes):
        return (
            ArtworkAnalysis(
                objects=list(objects),
                colors=["초록"],
                mood="기쁨",
                scene_guess="들판",
                style_fingerprint={"medium": "crayon"},
                safety_flags=[],
            ),
            _res(),
        )
    return understand


def _fake_speech(intent_obj):
    """발화 이해 페이크."""
    async def understand(db, router, transcript, child_age, character_names):
        return (intent_obj, _res())
    return understand


async def _fake_enhance(db, storage, artwork, *, child_id, budget, style_fp=None, character_hints=None):
    """원화 보정 페이크 — 아무것도 하지 않는다."""
    return None


async def _never_speech(db, router, transcript, child_age, character_names):
    raise AssertionError("발화 이해가 호출되면 안 됩니다")


def _run(db, project, storage, *, understand_fn, speech_fn=None, choose_fn=None):
    """UNDERSTANDING 핸들러를 페이크로 실행하고 출력 dict를 돌려준다."""
    job = create_job(db, project.id)
    router = LLMRouter(adapters={"openai": MockAdapter("{}")}, default="openai")
    kwargs = dict(
        storage=storage,
        router=router,
        understand_artwork_fn=understand_fn,
        understand_speech_fn=speech_fn or _never_speech,
        enhance_fn=_fake_enhance,
    )
    if choose_fn is not None:
        kwargs["choose_protagonist_fn"] = choose_fn
    return asyncio.run(handlers.understanding_handler(db, job, {}, **kwargs))


def _active_chars(db, child):
    bible = db.query(StoryBible).filter_by(child_id=child.id).first()
    if not bible:
        return []
    return db.query(Character).filter_by(story_bible_id=bible.id, status="active").all()


def test_speech_protagonist_creates_virtual_character(db_session):
    """발화에 명시된 주인공은 그림에 없어도 가상 생성되고 Bible에 등록된다."""
    objects = [{"label": "나무", "confidence": 0.9}]
    transcript = "주인공은 파란 로봇 삐용"
    intent = SpeechIntent(
        cleaned_text="주인공은 파란 로봇 삐용",
        intent="tell_story",
        key_elements=["로봇", "삐용"],
        emotion="기쁨",
        confidence=0.9,
    )
    project, child, storage = make_world(db_session, transcript=transcript)
    out = _run(db_session, project, storage, understand_fn=_fake_understand(objects), speech_fn=_fake_speech(intent))
    assert out["protagonist"]["source"] == "speech"
    assert out["protagonist"]["needs_visual_generation"] is True
    active_names = [c.name for c in _active_chars(db_session, child)]
    assert "삐용" in active_names


def test_artwork_person_becomes_protagonist(db_session):
    """그림에 사람과 나무가 있으면 사람이 주인공이 된다."""
    objects = [{"label": "사람", "confidence": 0.8}, {"label": "나무", "confidence": 0.9}]
    project, child, storage = make_world(db_session)
    out = _run(db_session, project, storage, understand_fn=_fake_understand(objects))
    assert out["protagonist"]["source"] == "artwork"
    assert out["protagonist"]["category"] == "person"


def test_bible_character_wins(db_session):
    """Bible 기존 캐릭터가 발화에 등장하면 최우선이고 새 캐릭터를 만들지 않는다."""
    bible_chars = [{"name": "핑핑", "kind": "creature", "immutable": {"species": "공룡", "color": "보라색"}, "mutable": {"likes": "딸기"}}]
    objects = [{"label": "나무", "confidence": 0.9}]
    transcript = "핑핑이랑 놀았어요"
    intent = SpeechIntent(
        cleaned_text="핑핑이랑 놀았어요",
        intent="tell_story",
        key_elements=["핑핑"],
        emotion="기쁨",
        confidence=0.9,
    )
    project, child, storage = make_world(db_session, transcript=transcript, bible_chars=bible_chars)
    out = _run(db_session, project, storage, understand_fn=_fake_understand(objects), speech_fn=_fake_speech(intent))
    assert out["protagonist"]["source"] == "bible"
    assert len(_active_chars(db_session, child)) == 1


def test_existing_same_name_character_is_reused(db_session):
    """제안 이름이 이미 있으면 재사용하고 행을 늘리지 않는다."""
    bible_chars = [{"name": "푸르미", "kind": "nature", "immutable": {"species": "식물친구"}, "mutable": {}}]
    objects = [{"label": "나무", "confidence": 0.9}]
    project, child, storage = make_world(db_session, bible_chars=bible_chars)
    count_before = len(_active_chars(db_session, child))
    assert count_before == 1
    out = _run(db_session, project, storage, understand_fn=_fake_understand(objects))
    count_after = len(_active_chars(db_session, child))
    assert count_after == 1
    assert out["protagonist"]["source"] == "artwork"


def test_summarize_puts_protagonist_first(db_session):
    """summarize_for_prompt 첫 줄에 주인공 이름과 시각 특징이 온다."""
    ctx = StoryContext(
        child={"age_years": 5, "dev_stage": "A", "vocab_level": 2},
        creativity_knobs={},
        protagonist={
            "source": "speech",
            "label": "로봇",
            "category": "object",
            "suggested_name": "삐용",
            "immutable": {
                "species": "로봇",
                "color": "파랑",
                "visual": "파랑 몸통에 둥근 눈과 웃는 표정이 있는 의인화된 로봇",
                "personification": True,
            },
            "mutable": {},
            "confidence": 0.9,
            "reason": "r",
            "needs_visual_generation": True,
        },
    )
    text = summarize_for_prompt(ctx)
    first_line = text.split("\n")[0]
    assert first_line.startswith("주인공: 삐용")
    assert "둥근 눈" in first_line


def test_protagonist_failure_does_not_break_job(db_session):
    """주인공 선정이 예외를 던져도 잡은 계속 진행된다."""
    objects = [{"label": "나무", "confidence": 0.9}]

    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    project, child, storage = make_world(db_session)
    out = _run(db_session, project, storage, understand_fn=_fake_understand(objects), choose_fn=boom)
    assert out["protagonist"] is None
    assert len(out["artwork_analyses"]) == 1
