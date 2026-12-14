import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter, MockAdapter
from app.engines.text_compress import (
    CHUNK_SUMMARY_PROMPT,
    ENGINE_NAME,
    MAX_CONCURRENT_CHUNKS,
    PROMPT_NAME,
    SEQUENTIAL_MAX_CHUNKS,
    _format_previous_events,
    compress_story_text,
    ensure_prompt,
    merge_summaries,
    render_story_brief,
    split_into_chunks,
)
from app.models import Base


def _summary(**kw) -> str:
    defaults = {
        "characters": [],
        "settings": [],
        "events": [],
        "emotions": [],
        "child_quotes": [],
        "objects": [],
    }
    defaults.update(kw)
    return json.dumps(defaults, ensure_ascii=False)


def _long_text(paragraphs: int, sentences_per_para: int = 12) -> str:
    paras = []
    for i in range(1, paragraphs + 1):
        sentences = []
        for j in range(1, sentences_per_para + 1):
            sentences.append(f"{i}번째 문단의 {j}번째 문장으로 아이가 놀이터에서 겪은 일을 적어둔 기록입니다.")
        paras.append(" ".join(sentences))
    return "\n\n".join(paras)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.mark.asyncio
async def test_short_text_skips_llm(db_session):
    text = "짧은 메모입니다. " * 20
    adapter = MockAdapter("{}")
    router = LLMRouter({"mock": adapter}, "mock")

    out = await compress_story_text(db_session, router, text)

    assert adapter.calls == []
    assert out["brief"] == text
    assert out["was_compressed"] is False
    assert out["chunks"] == 1
    assert out["cost_usd"] == 0.0
    assert out["skipped_chunks"] == 0
    assert out["truncated_input"] is False


def test_split_respects_sentence_boundaries():
    text = _long_text(14, 14)
    assert len(text) > 8000

    chunks = split_into_chunks(text, max_chars=2500, overlap=150)

    assert len(chunks) >= 4
    for c in chunks:
        assert len(c) <= 2500 + 150 + 1
        assert c.rstrip().endswith(".")

    assert chunks[1].startswith(chunks[0][-150:])
    assert any("1번째 문단의 1번째 문장" in c for c in chunks)

    assert split_into_chunks("짧다.") == ["짧다."]
    assert split_into_chunks("   ") == []


def test_merge_dedupes_and_keeps_all_quotes():
    s1 = {
        "characters": [{"name": "핑핑", "traits": "용감한"}],
        "settings": ["놀이터"],
        "events": ["미끄럼틀을 탔다"],
        "emotions": ["기쁨"],
        "child_quotes": ["나 무서워!"],
        "objects": ["공"],
    }
    s2 = {
        "characters": [{"name": "핑핑", "traits": "친절한, 용감한"}, {"name": "토토", "traits": ""}],
        "settings": ["놀이터", "모래밭"],
        "events": ["미끄럼틀을 탔다", "모래성을 만들었다"],
        "emotions": ["기쁨", "설렘"],
        "child_quotes": ["나 무서워!", "엄마 봐봐!"],
        "objects": ["공", "삽"],
    }

    m = merge_summaries([s1, s2])

    assert [c["name"] for c in m["characters"]] == ["핑핑", "토토"]
    assert m["characters"][0]["traits"] == "용감한, 친절한"
    assert m["settings"] == ["놀이터", "모래밭"]
    assert m["objects"] == ["공", "삽"]
    assert m["emotions"] == ["기쁨", "설렘"]
    assert m["events"] == ["미끄럼틀을 탔다", "모래성을 만들었다"]
    assert m["child_quotes"] == ["나 무서워!", "엄마 봐봐!"]

    m2 = merge_summaries([{"characters": "bad"}, None, 42, {}])
    assert m2["characters"] == [] and m2["child_quotes"] == []


def test_render_truncates_events_first_and_keeps_quotes():
    merged = {
        "characters": [{"name": "핑핑", "traits": "용감한"}],
        "settings": ["놀이터", "모래밭"],
        "objects": ["공"],
        "events": [f"{i}번째 사건이 길게 벌어졌고 아이는 그것을 아주 자세히 설명했습니다" for i in range(60)],
        "emotions": ["기쁨"],
        "child_quotes": ["나 무서워!", "엄마 봐봐!", "이거 내가 만든 거야!"],
    }

    full = render_story_brief(merged, max_chars=100000)
    assert len(full) > 2000

    brief = render_story_brief(merged, max_chars=2000)
    assert len(brief) <= 2000
    for q in merged["child_quotes"]:
        assert q in brief
    assert "핑핑" in brief
    assert brief.count("번째 사건") < 60
    assert "[아이가 한 말]" in brief

    assert render_story_brief({}) == ""


@pytest.mark.asyncio
async def test_broken_chunk_is_skipped(db_session):
    text = _long_text(12, 14)
    chunks = split_into_chunks(text)

    class PartialAdapter(LLMAdapter):
        name = "partial"

        def __init__(self, bad_user: str):
            self.bad_user = bad_user
            self.call_count = 0

        async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
            self.call_count += 1
            if user == self.bad_user:
                return LLMResult(
                    text="not json{",
                    model="partial",
                    tokens_in=0,
                    tokens_out=0,
                    cost_usd=0.0,
                    latency_ms=0,
                )
            return LLMResult(
                text=_summary(
                    child_quotes=["엄마 봐봐!"],
                    events=["놀았다"],
                    characters=[{"name": "핑핑", "traits": "용감한"}],
                ),
                model="partial",
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=0,
            )

    adapter = PartialAdapter(chunks[1])
    router = LLMRouter({"partial": adapter}, "partial")

    out = await compress_story_text(db_session, router, text)

    assert out["skipped_chunks"] == 1
    assert out["was_compressed"] is True
    assert out["chunks"] == len(chunks)
    assert "엄마 봐봐!" in out["brief"]
    assert "엄마 봐봐!" in out["child_quotes"]
    assert adapter.call_count == len(chunks) + 1


@pytest.mark.asyncio
async def test_input_over_limit_is_truncated(db_session):
    text = _long_text(80, 14)
    assert len(text) > 50000

    adapter = MockAdapter(_summary(events=["놀았다"], child_quotes=["안녕!"]))
    router = LLMRouter({"mock": adapter}, "mock")

    out = await compress_story_text(db_session, router, text, max_input_chars=50000)

    assert out["truncated_input"] is True
    assert out["was_compressed"] is True
    assert out["chunks"] == len(split_into_chunks(text[:50000]))


@pytest.mark.asyncio
async def test_concurrency_capped_at_three(db_session):
    class ConcurrencyProbe(LLMAdapter):
        name = "probe"

        def __init__(self):
            self.current = 0
            self.max_seen = 0
            self.payload = _summary(events=["놀았다"])

        async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
            self.current += 1
            self.max_seen = max(self.max_seen, self.current)
            await asyncio.sleep(0.01)
            self.current -= 1
            return LLMResult(
                text=self.payload,
                model="probe",
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.001,
                latency_ms=0,
            )

    text = _long_text(30, 14)
    assert len(split_into_chunks(text)) > SEQUENTIAL_MAX_CHUNKS

    probe = ConcurrencyProbe()
    router = LLMRouter({"probe": probe}, "probe")

    out = await compress_story_text(db_session, router, text)

    assert probe.max_seen <= MAX_CONCURRENT_CHUNKS
    assert probe.max_seen == 3
    assert out["cost_usd"] == pytest.approx(0.001 * out["chunks"])
    assert out["mode"] == "parallel"


def test_ensure_prompt_idempotent(db_session):
    first = ensure_prompt(db_session)
    second = ensure_prompt(db_session)

    assert first.id == second.id and first.is_active is True
    assert first.engine == ENGINE_NAME and first.name == PROMPT_NAME
    assert "child_quotes" in CHUNK_SUMMARY_PROMPT
    assert "원문 그대로" in CHUNK_SUMMARY_PROMPT
    assert "{{chunk}}" in CHUNK_SUMMARY_PROMPT
    assert "{{previous_events}}" in CHUNK_SUMMARY_PROMPT
    assert "새로 등장한 사건만" in CHUNK_SUMMARY_PROMPT


@pytest.mark.asyncio
async def test_sequential_passes_previous_events(db_session):
    """순차 처리: 직전 청크의 events가 다음 프롬프트에 렌더된다."""
    class RecordingProbe(LLMAdapter):
        name = "record"

        def __init__(self):
            self.systems = []
            self.current = 0
            self.max_seen = 0
            self.n = 0

        async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
            self.systems.append(system)
            self.current += 1
            self.max_seen = max(self.max_seen, self.current)
            await asyncio.sleep(0.01)
            self.current -= 1
            self.n += 1
            return LLMResult(
                text=_summary(events=[f"{self.n}번째 사건"], child_quotes=["엄마 봐봐!"]),
                model="record",
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=0,
            )

    text = _long_text(12, 14)
    assert len(split_into_chunks(text)) <= SEQUENTIAL_MAX_CHUNKS

    probe = RecordingProbe()
    router = LLMRouter({"record": probe}, "record")

    out = await compress_story_text(db_session, router, text)

    assert out["mode"] == "sequential"
    assert probe.max_seen == 1
    assert "(없음 — 첫 조각입니다)" in probe.systems[0]
    assert "1번째 사건" in probe.systems[1]
    assert all("직전 조각에서 이미 정리된 사건" in s for s in probe.systems)


def test_format_previous_events():
    """직전 events 렌더링 헬퍼."""
    assert "없음" in _format_previous_events([])
    assert _format_previous_events(["a", "  ", "b"]) == "- a\n- b"
    assert _format_previous_events([f"e{i}" for i in range(30)], limit=3) == "- e27\n- e28\n- e29"
