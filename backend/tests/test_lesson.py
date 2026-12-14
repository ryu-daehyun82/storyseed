"""원하는 교훈(이번 책 한정)이 이야기 생성에 반영되는지 검증한다(목 LLM)."""

import json

import pytest

from app.engines.llm_router import LLMResult, LLMRouter
from app.engines.story_engine import (
    LESSON_PRESET_TAGS,
    StoryDraft,
    format_lesson_block,
    generate_story,
)
from app.workers.handlers import story_handler
from tests.test_outline_wiring import (
    UND_CTX,
    SequencedAdapter,
    _legacy_fn,
    canned_story,
    db_session,
    make_ctx,
    make_world,
)


def _lesson_capturing_fn(box):
    async def fn(db, router, sctx, *, child_nickname, outline_chapters=None, chapter_directives=None, lesson_tags=None, lesson_custom=""):
        box["lesson_tags"] = lesson_tags
        box["lesson_custom"] = lesson_custom
        return (
            StoryDraft(
                title="t",
                logline="l",
                pages=[{"page_no": 1, "text": "본문", "narrative_beat": "ki", "illustration_note": {}, "emotion_tags": [], "child_quote_used": None}],
            ),
            LLMResult(text="", model="fake", tokens_in=1, tokens_out=1, cost_usd=0.001, latency_ms=1),
        )
    return fn


@pytest.mark.asyncio
async def test_no_lesson_keeps_prompt_unchanged(db_session):
    """교훈 없을 때 시스템 프롬프트 변경 없음"""
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    await generate_story(db_session, router, make_ctx(), child_nickname="새싹이")
    assert "[이번 책의 교훈]" not in adapter.calls[0]["system"]
    assert format_lesson_block() == ""
    assert format_lesson_block([], "") == ""
    assert format_lesson_block([], None) == ""


@pytest.mark.asyncio
async def test_lesson_tags_rendered(db_session):
    """교훈 태그가 시스템 프롬프트에 렌더됨"""
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    await generate_story(db_session, router, make_ctx(), child_nickname="새싹이", lesson_tags=["나눔", "용기"])
    system = adapter.calls[0]["system"]
    assert "[이번 책의 교훈]" in system
    assert "나눔" in system
    assert "용기" in system


@pytest.mark.asyncio
async def test_lesson_custom_rendered(db_session):
    """교훈 커스텀이 시스템 프롬프트에 렌더됨"""
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    await generate_story(db_session, router, make_ctx(), child_nickname="새싹이", lesson_custom="친구가 속상해할 때 먼저 말 걸어주기")
    system = adapter.calls[0]["system"]
    assert "친구가 속상해할 때 먼저 말 걸어주기" in system


@pytest.mark.asyncio
async def test_lesson_tags_and_custom_rendered(db_session):
    """교훈 태그와 커스텀이 함께 렌더됨"""
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    await generate_story(db_session, router, make_ctx(), child_nickname="새싹이", lesson_tags=["나눔"], lesson_custom="먼저 말 걸어주기")
    system = adapter.calls[0]["system"]
    assert "나눔" in system
    assert "먼저 말 걸어주기" in system


@pytest.mark.asyncio
async def test_lesson_block_forbids_preaching(db_session):
    """교훈 블록이 설교 금지·중반 심기·행동 표시 지시 포함"""
    block = format_lesson_block(["나눔"], "")
    assert "설교" in block
    assert "중반" in block
    assert "인물의 선택" in block


@pytest.mark.asyncio
async def test_lesson_woven_parsed_from_llm(db_session):
    """교훈이 LLM 응답에서 파싱됨"""
    d = json.loads(canned_story())
    d["lesson_woven"] = "친구와 딸기를 나누는 장면에서 드러난다"
    draft = StoryDraft.from_llm_json(d)
    assert draft.lesson_woven == "친구와 딸기를 나누는 장면에서 드러난다"
    assert draft.to_dict()["lesson_woven"] == "친구와 딸기를 나누는 장면에서 드러난다"

    draft_no_lesson = StoryDraft.from_llm_json(json.loads(canned_story()))
    assert draft_no_lesson.lesson_woven == ""


@pytest.mark.asyncio
async def test_handler_passes_lesson_options(db_session):
    """핸들러가 교훈 옵션을 전달함"""
    box = {}
    project, job = make_world(db_session, options={"lesson": {"tags": ["나눔"], "custom": "먼저 말 걸어주기"}})
    adapter = SequencedAdapter([canned_story()])
    router = LLMRouter({"seq": adapter}, "seq")
    await story_handler(db_session, job, UND_CTX, router=router, generate_story_fn=_lesson_capturing_fn(box))
    assert box["lesson_tags"] == ["나눔"]
    assert box["lesson_custom"] == "먼저 말 걸어주기"

    box_legacy = {}
    project_legacy, job_legacy = make_world(db_session)
    out_legacy = await story_handler(db_session, job_legacy, UND_CTX, router=router, generate_story_fn=_legacy_fn(box_legacy))
    assert out_legacy["draft"]["title"] == "t"
    assert box_legacy["called"] is True


def test_preset_tags():
    """프리셋 태그 12개 포함 검증"""
    assert len(LESSON_PRESET_TAGS) == 12
    assert "나눔" in LESSON_PRESET_TAGS
    assert "약속지키기" in LESSON_PRESET_TAGS
