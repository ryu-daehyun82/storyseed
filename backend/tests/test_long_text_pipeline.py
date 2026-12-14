"""긴 텍스트 압축의 파이프라인 배선 테스트(목 엔진)."""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, ChildProfile, StoryBible
from app.models.creation import Project, VoiceNote
from app.models.ops import GenerationJob
from app.engines.llm_router import LLMResult, LLMRouter, MockAdapter
from app.engines.protagonist import ProtagonistPick
from app.engines.speech_understanding import SpeechIntent
from app.engines.story_engine import StoryDraft
from app.workers import handlers
from app.workers.handlers import COMPRESS_THRESHOLD_CHARS


def _res():
    return LLMResult(text="", model="fake", tokens_in=1, tokens_out=1, cost_usd=0.001, latency_ms=1)


def _router():
    return LLMRouter({"mock": MockAdapter("{}")}, "mock")


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


def make_world(db, transcript):
    user = User(email=f"lt_{uuid4().hex[:8]}@test.com", display_name="p")
    db.add(user)
    db.flush()
    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db.add(child)
    db.flush()
    db.add(ChildProfile(child_id=child.id, approval_mode=True, tts_voice_pref="warm_female", language="ko"))
    db.flush()
    db.add(StoryBible(child_id=child.id, version=1))
    db.flush()
    project = Project(child_id=child.id, title_hint="핑핑", target_page_count=3)
    db.add(project)
    db.flush()
    voice = VoiceNote(project_id=project.id, child_id=child.id, s3_key_original="", duration_seconds=0, transcript=transcript)
    db.add(voice)
    db.flush()
    job = GenerationJob(project_id=project.id, status="QUEUED", total_cost_usd=0.0)
    db.add(job)
    db.flush()
    db.commit()
    return project, child, voice, job


QUOTES = ["엄마 나 무서워!", "이거 내가 만든 거야!", "핑핑아 같이 가자!"]
BRIEF = "[일어난 일]\n1. 놀이터에서 놀았다"


class SpeechSpy:
    def __init__(self):
        self.seen = []

    async def __call__(self, db, router, text, age, names):
        self.seen.append(text)
        return (
            SpeechIntent(cleaned_text=text[:80], intent="tell_story", key_elements=["핑핑"], emotion="기쁨", confidence=0.9),
            _res(),
        )


class CompressSpy:
    def __init__(self):
        self.seen = []

    async def __call__(self, db, router, text):
        self.seen.append(text)
        return {
            "brief": BRIEF,
            "was_compressed": True,
            "chunks": 3,
            "skipped_chunks": 1,
            "child_quotes": list(QUOTES),
            "cost_usd": 0.032,
            "truncated_input": False,
            "mode": "sequential",
        }


async def boom_compress(db, router, text):
    raise RuntimeError("boom")


async def fake_protagonist(*a, **kw):
    return ProtagonistPick(
        source="speech", label="핑핑", category="creature", suggested_name="핑핑", confidence=0.9, reason="테스트"
    )


@pytest.mark.asyncio
async def test_short_transcript_skips_compression(db_session):
    """3천 자 이하 transcript는 압축 엔진을 부르지 않는다."""
    transcript = "가나다라마 " * 50
    project, child, voice, job = make_world(db_session, transcript)
    compress = CompressSpy()
    speech = SpeechSpy()

    out = await handlers.understanding_handler(
        db_session, job, {}, router=_router(),
        understand_speech_fn=speech, compress_fn=compress, choose_protagonist_fn=fake_protagonist,
    )

    assert compress.seen == []
    assert out["was_compressed"] is False
    assert out["compression"] is None
    assert speech.seen == [transcript]


@pytest.mark.asyncio
async def test_long_transcript_is_compressed_and_recorded(db_session):
    """3천 자 초과면 압축하고, 지표를 understanding·job_steps에 기록한다(원문 불변)."""
    transcript = "아이가 놀이터에서 겪은 일을 부모가 받아적은 긴 메모입니다. " * 140
    assert len(transcript) > COMPRESS_THRESHOLD_CHARS
    project, child, voice, job = make_world(db_session, transcript)
    compress = CompressSpy()
    speech = SpeechSpy()

    out = await handlers.understanding_handler(
        db_session, job, {}, router=_router(),
        understand_speech_fn=speech, compress_fn=compress, choose_protagonist_fn=fake_protagonist,
    )

    assert compress.seen == [transcript]
    assert out["was_compressed"] is True
    assert out["compression"]["chunks"] == 3
    assert out["compression"]["skipped_chunks"] == 1
    assert speech.seen == [BRIEF]

    db_session.refresh(voice)
    assert voice.transcript == transcript
    u = voice.understanding
    assert u["was_compressed"] is True and u["chunks"] == 3 and u["skipped_chunks"] == 1
    assert u["compressed_brief"].startswith("[일어난 일]")
    assert u["child_quotes"] == QUOTES

    db_session.refresh(job)
    assert job.total_cost_usd >= 0.032


@pytest.mark.asyncio
async def test_compression_failure_falls_back(db_session):
    """압축이 터져도 잡을 죽이지 않고 원문 앞부분으로 폴백한다."""
    transcript = "아이가 놀이터에서 겪은 일을 부모가 받아적은 긴 메모입니다. " * 140
    project, child, voice, job = make_world(db_session, transcript)
    speech = SpeechSpy()

    out = await handlers.understanding_handler(
        db_session, job, {}, router=_router(),
        understand_speech_fn=speech, compress_fn=boom_compress, choose_protagonist_fn=fake_protagonist,
    )

    assert out["was_compressed"] is False
    assert "boom" in out["compression"]["error"]
    assert speech.seen == [transcript[:COMPRESS_THRESHOLD_CHARS]]
    assert out["speech_intent"] is not None


@pytest.mark.asyncio
async def test_child_quotes_reach_story_context(db_session):
    """아이 대사는 Story Context(이야기 프롬프트 입력)까지 원문 그대로 살아남는다."""
    transcript = "아이가 놀이터에서 겪은 일을 부모가 받아적은 긴 메모입니다. " * 140
    project, child, voice, job = make_world(db_session, transcript)
    compress = CompressSpy()
    speech = SpeechSpy()

    out = await handlers.understanding_handler(
        db_session, job, {}, router=_router(),
        understand_speech_fn=speech, compress_fn=compress, choose_protagonist_fn=fake_protagonist,
    )

    captured = {}

    async def fake_generate_story(db, router, sctx, *, child_nickname, **kwargs):
        captured["ctx"] = sctx
        pages = [
            {
                "page_no": i,
                "text": f"핑핑 이야기 {i}",
                "narrative_beat": "기",
                "illustration_note": {"description": f"장면 {i}"},
                "emotion_tags": ["기쁨"],
                "child_quote_used": None,
            }
            for i in (1, 2, 3)
        ]
        return StoryDraft(title="핑핑과 놀이터", logline="핑핑이 논다", pages=pages), _res()

    await handlers.story_handler(
        db_session, job, {"UNDERSTANDING": out}, router=_router(), generate_story_fn=fake_generate_story
    )

    cleaned = captured["ctx"].speech_intent["transcript_cleaned"]
    for q in QUOTES:
        assert q in cleaned
