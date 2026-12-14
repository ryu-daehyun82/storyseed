"""아웃라인·개입이 STORY 단계에 반영되는지 검증한다(목 LLM)."""

import json
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.context_builder import StoryContext
from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter
from app.engines.story_engine import StoryDraft, format_outline_block, generate_story
from app.models import Base, Child, ChildProfile, User
from app.models.creation import Project
from app.workers.handlers import story_handler
from app.workers.pipeline import create_job


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


class SequencedAdapter(LLMAdapter):
    name = "seq"

    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.calls = []
        self._i = 0

    async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
        self.calls.append({
            "system": system,
            "user": user,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "json_mode": json_mode,
        })
        idx = min(self._i, len(self.responses) - 1)
        self._i += 1
        return LLMResult(
            text=self.responses[idx],
            model="seq-model",
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            latency_ms=0,
        )


def make_ctx():
    """StoryContext 팩토리."""
    return StoryContext(
        child={
            "child_ref": "chd_test1234",
            "age_years": 5,
            "dev_stage": "A",
            "vocab_level": 2,
            "interests_tags": [],
            "locale": "ko",
        },
        artwork_analysis={
            "objects": [{"label": "보라 공룡"}],
            "palette": ["보라"],
            "mood": "신남",
            "scene_hint": "딸기 언덕",
            "style_fingerprint": {},
            "safety_flags": [],
        },
        speech_intent={
            "transcript_cleaned": "핑핑이가 딸기를 먹었대",
            "confidence": 0.9,
            "intent": "경험 이야기",
            "key_elements": ["딸기"],
            "emotion": "기쁨",
        },
        parent_settings={
            "safety_level": "standard",
            "banned_topics": [],
            "education_tags": ["sharing"],
            "artwork_preserve_mode": "original_as_is",
            "language_style": None,
        },
        story_bible_refs={"characters": [], "world": None},
        series_context={
            "is_series": False,
            "series_id": None,
            "volume_number": 1,
            "previous_volume_summary": None,
            "unresolved_hooks": [],
            "recurring_motifs": [],
        },
        creativity_knobs={
            "expansion_level": 2,
            "respect_rules": [],
            "humor_level": 1,
            "target_page_count": 12,
            "target_sentences_per_page": 2,
        },
    )


def canned_story(pages: int = 6) -> str:
    """StoryDraft 스키마를 만족하는 캔 응답 JSON 문자열."""
    return json.dumps(
        {
            "title": "테스트 스토리",
            "logline": "테스트 로그라인",
            "pages": [
                {
                    "page_no": i,
                    "text": f"{i}번째 문장이에요.",
                    "narrative_beat": "ki",
                    "illustration_note": {
                        "characters": [],
                        "setting": "",
                        "action": "",
                        "expressions": {},
                        "camera": "wide",
                    },
                    "emotion_tags": [],
                    "child_quote_used": None,
                }
                for i in range(1, pages + 1)
            ],
            "characters_used": [],
            "new_canon_candidates": [],
            "series_hook": None,
            "education_weave_note": "",
        },
        ensure_ascii=False,
    )


def make_world(db, options=None):
    """테스트용 사용자/아동/프로필/프로젝트/잡을 만든다."""
    user = User(email=f"outline_{uuid4().hex[:8]}@test.com", display_name="p")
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

    project = Project(
        child_id=child.id, title_hint="핑핑", target_page_count=6, options=options or {}
    )
    db.add(project)
    db.flush()
    db.commit()

    job = create_job(db, project.id)
    return project, job


OUTLINE = {
    "chapters": [
        {
            "index": 1,
            "beat": "ki",
            "title": "숲으로 가는 길",
            "summary": "새싹이가 숲으로 모험을 떠난다",
            "options": [{"id": "a", "label": "신나게 달린다", "emoji": "🏃"}],
        },
        {
            "index": 2,
            "beat": "seung",
            "title": "이상한 발자국",
            "summary": "숲에서 신기한 발자국을 찾는다",
            "options": [{"id": "a", "label": "용감하게 맞선다", "emoji": "💪"}],
        },
        {
            "index": 3,
            "beat": "jeon",
            "title": "무너진 다리",
            "summary": "앞을 막는 무너진 다리를 발견한다",
            "options": [{"id": "a", "label": "신중하게 건넌다", "emoji": "🌉"}],
        },
        {
            "index": 4,
            "beat": "gyeol",
            "title": "함께 건넌 아침",
            "summary": "모두 함께 건너 새 아침을 맞는다",
            "options": [{"id": "a", "label": "기쁘게 웃는다", "emoji": "😊"}],
        },
    ]
}

UND_CTX = {
    "UNDERSTANDING": {
        "artwork_analysis": {
            "objects": [{"label": "보라 공룡", "color": "보라"}],
            "colors": ["보라"],
            "mood": "기쁨",
            "scene_guess": "풀밭",
            "style_fingerprint": {"medium": "crayon"},
            "safety_flags": []
        },
        "speech_intent": None,
        "artwork_analyses": []
    }
}


def _draft():
    return StoryDraft(
        title="t",
        logline="l",
        pages=[
            {
                "page_no": 1,
                "text": "본문",
                "narrative_beat": "ki",
                "illustration_note": {},
                "emotion_tags": [],
                "child_quote_used": None,
            }
        ],
    )


def _res():
    return LLMResult(text="", model="fake", tokens_in=1, tokens_out=1, cost_usd=0.001, latency_ms=1)


def _capturing_fn(box):
    """아웃라인 인자를 받아 box에 기록하는 가짜 생성 함수."""

    async def fn(db, router, sctx, *, child_nickname, outline_chapters=None, chapter_directives=None):
        box["child_nickname"] = child_nickname
        box["outline_chapters"] = outline_chapters
        box["chapter_directives"] = chapter_directives
        return (_draft(), _res())

    return fn


def _legacy_fn(box):
    """레거시 서명 — 아웃라인 인자가 전달되면 TypeError로 실패한다."""

    async def fn(db, router, sctx, *, child_nickname):
        box["called"] = True
        return (_draft(), _res())

    return fn


@pytest.mark.asyncio
async def test_outline_not_confirmed_keeps_legacy_path(db_session):
    """outline_status가 awaiting_input이면 레거시 경로 사용"""
    project, job = make_world(db_session, options={"outline_status": "awaiting_input", "outline": OUTLINE})
    box = {}
    fn = _legacy_fn(box)
    router = LLMRouter({"seq": SequencedAdapter([canned_story()])}, "seq")
    out = await story_handler(db_session, job, UND_CTX, router=router, generate_story_fn=fn)
    assert out["draft"]["title"] == "t"
    assert box["called"] is True


@pytest.mark.asyncio
async def test_no_options_keeps_legacy_path(db_session):
    """options가 없으면 레거시 경로 사용"""
    project, job = make_world(db_session)
    box = {}
    fn = _legacy_fn(box)
    router = LLMRouter({"seq": SequencedAdapter([canned_story()])}, "seq")
    out = await story_handler(db_session, job, UND_CTX, router=router, generate_story_fn=fn)
    assert out["draft"]["title"] == "t"
    assert box["called"] is True


@pytest.mark.asyncio
async def test_confirmed_outline_renders_chapter_titles(db_session):
    """확정된 outline의 챕터 제목들이 시스템 프롬프트에 렌더링됨"""
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    outline_chapters = [
        {k: c[k] for k in ("index", "title", "summary", "beat")}
        for c in OUTLINE["chapters"]
    ]
    await generate_story(
        db_session,
        router,
        make_ctx(),
        child_nickname="새싹이",
        outline_chapters=outline_chapters,
        chapter_directives=[]
    )
    system_msg = adapter.calls[0]["system"]
    assert "[챕터 뼈대" in system_msg
    assert "숲으로 가는 길" in system_msg
    assert "이상한 발자국" in system_msg
    assert "무너진 다리" in system_msg
    assert "함께 건넌 아침" in system_msg


@pytest.mark.asyncio
async def test_choice_label_becomes_directive(db_session):
    """선택지 레이블이 chapter_directives로 변환됨"""
    project, job = make_world(
        db_session,
        options={
            "outline_status": "confirmed",
            "outline": OUTLINE,
            "outline_interventions": [
                {"chapter_index": 2, "choice_id": "a", "choice_label": "용감하게 맞선다", "text": None, "by": "child"}
            ]
        }
    )
    box = {}
    fn = _capturing_fn(box)
    router = LLMRouter({"seq": SequencedAdapter([canned_story()])}, "seq")
    out = await story_handler(db_session, job, UND_CTX, router=router, generate_story_fn=fn)
    assert box["chapter_directives"] == [
        {"chapter_index": 2, "directive": "이 대목은 '용감하게 맞선다' 방향으로 전개한다"}
    ]
    assert len(box["outline_chapters"]) == 4
    titles = [t["title"] for t in box["outline_chapters"]]
    assert titles == ["숲으로 가는 길", "이상한 발자국", "무너진 다리", "함께 건넌 아침"]


@pytest.mark.asyncio
async def test_parent_intervention_marked_as_hint(db_session):
    """부모의 text 지시사항에 (보조 힌트) 마크가 붙음"""
    project, job = make_world(
        db_session,
        options={
            "outline_status": "confirmed",
            "outline": OUTLINE,
            "outline_interventions": [
                {"chapter_index": 2, "choice_id": "a", "choice_label": "용감하게 맞선다", "text": None, "by": "child"},
                {"chapter_index": 2, "choice_id": None, "choice_label": None, "text": "다리를 고치는 장면을 넣어 주세요", "by": "parent"}
            ]
        }
    )
    box = {}
    fn = _capturing_fn(box)
    router = LLMRouter({"seq": SequencedAdapter([canned_story()])}, "seq")
    out = await story_handler(db_session, job, UND_CTX, router=router, generate_story_fn=fn)
    assert len(box["chapter_directives"]) == 2
    assert not box["chapter_directives"][0]["directive"].startswith("(보조 힌트)")
    assert box["chapter_directives"][1]["directive"].startswith("(보조 힌트) ")
    assert "다리를 고치는" in box["chapter_directives"][1]["directive"]
    formatted = format_outline_block(OUTLINE["chapters"], box["chapter_directives"])
    assert "(보조 힌트)" in formatted
    assert "아이의 지시를 우선" in formatted


@pytest.mark.asyncio
async def test_empty_interventions_still_generates(db_session):
    """interventions이 비어있어도 generate_story 호출됨"""
    project, job = make_world(
        db_session,
        options={
            "outline_status": "confirmed",
            "outline": OUTLINE,
            "outline_interventions": []
        }
    )
    box = {}
    fn = _capturing_fn(box)
    router = LLMRouter({"seq": SequencedAdapter([canned_story()])}, "seq")
    out = await story_handler(db_session, job, UND_CTX, router=router, generate_story_fn=fn)
    assert out["draft"]["title"] == "t"
    assert box["chapter_directives"] == []
    assert len(box["outline_chapters"]) == 4


@pytest.mark.asyncio
async def test_prompt_unchanged_without_outline(db_session):
    """outline 인자 없이 호출하면 프롬프트에서 outline 관련 섹션이 없음"""
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    await generate_story(db_session, router, make_ctx(), child_nickname="새싹이")
    system_msg = adapter.calls[0]["system"]
    assert "[챕터 뼈대" not in system_msg
    assert "[아이의 챕터 지시]" not in system_msg
    assert format_outline_block([], []) == ""
    assert format_outline_block(None) == ""
