import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.context_builder import StoryContext
from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter, MockAdapter
from app.engines.story_engine import (
    CHILD_ALIAS,
    STORY_TEMPLATE,
    StoryGenerationError,
    StoryDraft,
    ensure_prompt,
    generate_story,
    revise_story,
    STORY_MAX_OUTPUT_TOKENS,
)
from app.models import Base
from app.models.ops import PromptVersion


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
        self.calls.append({"system": system, "user": user, "temperature": temperature, "max_tokens": max_tokens, "json_mode": json_mode})
        idx = min(self._i, len(self.responses) - 1)
        self._i += 1
        return LLMResult(text=self.responses[idx], model="seq-model", tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0)


def make_ctx():
    return StoryContext(
        child={"child_ref": "chd_test1234", "age_years": 5, "dev_stage": "A", "vocab_level": 2, "interests_tags": [], "locale": "ko"},
        artwork_analysis={"objects": [{"label": "보라 공룡"}, {"label": "딸기"}], "palette": ["보라", "빨강"], "mood": "신남", "scene_hint": "딸기 언덕", "style_fingerprint": {}, "safety_flags": []},
        speech_intent={"transcript_cleaned": "새싹이는 핑핑이가 딸기를 먹었대", "confidence": 0.9, "intent": "경험 이야기", "key_elements": ["딸기"], "emotion": "기쁨"},
        parent_settings={"safety_level": "standard", "banned_topics": [], "education_tags": ["sharing"], "artwork_preserve_mode": "original_as_is", "language_style": None},
        story_bible_refs={"characters": [{"character_id": "chr_0", "name": "핑핑", "summary_for_llm": "핑핑: 공룡. 겁 많음. 딸기 좋아함", "immutable_traits": ["몸 색=보라색"], "current_arc": None, "is_new_this_volume": False}], "world": None},
        series_context={"is_series": False, "series_id": None, "volume_number": 1, "previous_volume_summary": None, "unresolved_hooks": [], "recurring_motifs": []},
        creativity_knobs={"expansion_level": 2, "respect_rules": ["'딸기'은(는) 아이 설정이다. 부정·번복 금지."], "humor_level": 1, "target_page_count": 12, "target_sentences_per_page": 2},
    )


def canned_story(pages: int = 12) -> str:
    return json.dumps({
        "title": "핑핑의 딸기 모험",
        "logline": "핑핑이가 딸기를 나눠 먹는 이야기",
        "pages": [
            {"page_no": i, "text": f"{i}번째 이야기 문장이에요.", "narrative_beat": "ki",
             "illustration_note": {"characters": ["핑핑"], "setting": "딸기 언덕", "action": "웃기", "expressions": {"핑핑": "기쁨"}, "camera": "wide"},
             "emotion_tags": ["기쁨"], "child_quote_used": "딸기를 먹었대" if i == 1 else None}
            for i in range(1, pages + 1)
        ],
        "characters_used": ["핑핑"],
        "new_canon_candidates": [],
        "series_hook": None,
        "education_weave_note": "나눔을 행동으로 표현",
    }, ensure_ascii=False)


@pytest.mark.asyncio
async def test_generate_story_happy_path(db_session):
    adapter = MockAdapter(canned_story(12))
    router = LLMRouter({"mock": adapter}, "mock")
    draft, result = await generate_story(db_session, router, make_ctx(), child_nickname="새싹이")
    assert draft.title == "핑핑의 딸기 모험"
    assert len(draft.pages) == 12
    for page in draft.pages:
        assert "illustration_note" in page
        assert "characters" in page["illustration_note"]
        assert "setting" in page["illustration_note"]
        assert "action" in page["illustration_note"]
    assert draft.synopsis == draft.logline
    assert result.model == "mock-model"
    assert adapter.calls[0]["json_mode"] is True
    assert adapter.calls[0]["max_tokens"] == STORY_MAX_OUTPUT_TOKENS


@pytest.mark.asyncio
async def test_nickname_masked_in_prompt(db_session):
    adapter = MockAdapter(canned_story(12))
    router = LLMRouter({"mock": adapter}, "mock")
    await generate_story(db_session, router, make_ctx(), child_nickname="새싹이")
    system_text = adapter.calls[0]["system"]
    user_text = adapter.calls[0]["user"]
    assert "새싹이" not in system_text
    assert "새싹이" not in user_text
    assert CHILD_ALIAS in system_text
    assert "딸기" in system_text


@pytest.mark.asyncio
async def test_generate_retry_then_success(db_session):
    adapter = SequencedAdapter(["{깨진 json", canned_story(12)])
    router = LLMRouter({"seq": adapter}, "seq")
    draft, _ = await generate_story(db_session, router, make_ctx(), child_nickname="새싹이")
    assert draft.title == "핑핑의 딸기 모험"
    assert len(adapter.calls) == 2
    assert adapter.calls[1]["temperature"] < adapter.calls[0]["temperature"]


@pytest.mark.asyncio
async def test_generate_retry_exhausted(db_session):
    adapter = SequencedAdapter(["{x", "{y"])
    router = LLMRouter({"seq": adapter}, "seq")
    with pytest.raises(StoryGenerationError):
        await generate_story(db_session, router, make_ctx(), child_nickname="새싹이")
    assert len(adapter.calls) == 2


def test_ensure_prompt_replaces_placeholder(db_session):
    db_session.add(PromptVersion(
        engine="story",
        name="story_main_ko",
        version=1,
        template="[placeholder — 태스크 11에서 ST-SYS-v5 등록]",
        is_active=True,
    ))
    db_session.flush()
    pv = ensure_prompt(db_session)
    assert pv.version == 2
    assert pv.is_active is True
    assert pv.template == STORY_TEMPLATE
    old_pv = db_session.query(PromptVersion).filter(
        PromptVersion.engine == "story",
        PromptVersion.name == "story_main_ko",
        PromptVersion.version == 1,
    ).one()
    assert old_pv.is_active is False


def test_ensure_prompt_idempotent(db_session):
    pv1 = ensure_prompt(db_session)
    pv2 = ensure_prompt(db_session)
    assert pv2.version == pv1.version
    count = db_session.query(PromptVersion).filter(
        PromptVersion.engine == "story",
        PromptVersion.name == "story_main_ko",
    ).count()
    assert count == 1


@pytest.mark.asyncio
async def test_revise_story_sends_violations(db_session):
    adapter = MockAdapter(canned_story(12))
    router = LLMRouter({"mock": adapter}, "mock")
    draft = StoryDraft.from_llm_json(json.loads(canned_story(12)))
    violations = [{"axis": "safety", "rule": "banned_word:귀신", "severity": "critical", "page_no": 3, "detail": "금칙어", "quote": "귀신이 나왔어요", "reason": "안전 수위 위반", "fix_suggestion": "호기심 유발로 순화"}]
    new_draft, _ = await revise_story(db_session, router, draft, violations, make_ctx(), child_nickname="새싹이")
    user_text = adapter.calls[0]["user"]
    assert "3페이지" in user_text
    assert "다음 페이지만 수정하세요" in user_text
    assert "새싹이" not in user_text
    assert new_draft.title == "핑핑의 딸기 모험"


def test_from_llm_json_missing_title():
    with pytest.raises(ValueError):
        StoryDraft.from_llm_json({"pages": [{"page_no": 1, "text": "x"}]})
    draft = StoryDraft.from_llm_json({
        "title": "t",
        "pages": [
            {"page_no": 1, "text": "x", "scene_brief": {"characters": [], "setting": "s", "action": "a"}, "emotion_tag": "기쁨"}
        ]
    })
    assert draft.pages[0]["illustration_note"]["setting"] == "s"
    assert draft.pages[0]["emotion_tags"] == ["기쁨"]
