import json
import math
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.llm_router import LLMAdapter, LLMRouter, LLMResult, MockAdapter
from app.engines.speech_understanding import (
    DEFAULT_POSTPROCESS_TEMPLATE,
    ENGINE_NAME,
    PROMPT_NAME,
    SpeechUnderstandingError,
    ensure_prompt,
    transcribe_audio,
    understand_speech,
)
from app.models import Base


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


def test_ensure_prompt_idempotent(db_session):
    first = ensure_prompt(db_session)
    second = ensure_prompt(db_session)
    assert first.id == second.id
    assert first.is_active is True
    assert first.engine == ENGINE_NAME
    assert first.name == PROMPT_NAME


@pytest.mark.asyncio
async def test_understand_speech_happy_path(db_session):
    canned = json.dumps({
        "cleaned_text": "핑핑이가 딸기를 먹었어. 그리고 무서웠어.",
        "intent": "경험 이야기",
        "key_elements": ["딸기", "무서움"],
        "emotion": "fear",
        "confidence": 0.9,
    })
    adapter = MockAdapter(canned)
    router = LLMRouter(adapters={"mock": adapter}, default="mock")
    intent, result = await understand_speech(
        db_session,
        router,
        transcript="핑핑이가 딸기 머거써",
        child_age=5,
        character_names=["핑핑", "코코"],
    )
    assert intent.cleaned_text == "핑핑이가 딸기를 먹었어. 그리고 무서웠어."
    assert intent.intent == "경험 이야기"
    assert intent.key_elements == ["딸기", "무서움"]
    assert intent.emotion == "fear"
    assert intent.confidence == 0.9
    assert result.model == "mock-model"
    assert len(adapter.calls) == 1
    call = adapter.calls[0]
    assert call["json_mode"] is True
    assert "핑핑, 코코" in call["system"]
    assert "핑핑이가 딸기 머거써" in call["system"]
    assert "5" in call["system"]


@pytest.mark.asyncio
async def test_understand_speech_retry_success(db_session):
    valid_json = json.dumps({
        "cleaned_text": "고양이가 뛰어갔어",
        "intent": "동물 관찰",
        "key_elements": ["고양이"],
        "emotion": "기쁨",
        "confidence": 0.8,
    })

    class FlakyAdapter(LLMAdapter):
        name = "flaky"

        def __init__(self):
            self.call_count = 0

        async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
            self.call_count += 1
            if self.call_count == 1:
                text = "not json{"
            else:
                text = valid_json
            return LLMResult(
                text=text,
                model="flaky",
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=0,
            )

    adapter = FlakyAdapter()
    router = LLMRouter(adapters={"flaky": adapter}, default="flaky")
    intent, _ = await understand_speech(
        db_session,
        router,
        transcript="야옹",
        child_age=4,
        character_names=["나비"],
    )
    assert intent.cleaned_text == "고양이가 뛰어갔어"
    assert adapter.call_count == 2


@pytest.mark.asyncio
async def test_understand_speech_always_broken(db_session):
    class BrokenAdapter(LLMAdapter):
        name = "broken"

        def __init__(self):
            self.call_count = 0

        async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
            self.call_count += 1
            return LLMResult(
                text="not json{",
                model="broken",
                tokens_in=0,
                tokens_out=0,
                cost_usd=0.0,
                latency_ms=0,
            )

    adapter = BrokenAdapter()
    router = LLMRouter(adapters={"broken": adapter}, default="broken")
    with pytest.raises(SpeechUnderstandingError):
        await understand_speech(
            db_session,
            router,
            transcript="test",
            child_age=3,
            character_names=[],
        )
    assert adapter.call_count == 2


@pytest.mark.asyncio
async def test_transcribe_audio_sends_character_prompt(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "text": "안녕",
                "language": "ko",
                "duration": 1.2,
                "segments": [
                    {"avg_logprob": -0.1},
                    {"avg_logprob": -0.3},
                ],
            }

    captured = {}

    async def fake_post(self, url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(
        "app.engines.speech_understanding.get_settings",
        lambda: SimpleNamespace(openai_api_key="test-key"),
    )

    result = await transcribe_audio(b"bytes", "a.m4a", ["핑핑"])

    assert captured["data"]["model"] == "whisper-1"
    assert "핑핑" in captured["data"]["prompt"]
    assert captured["files"]["file"][0] == "a.m4a"
    assert result["text"] == "안녕"
    expected = (math.exp(-0.1) + math.exp(-0.3)) / 2
    assert result["confidence"] == pytest.approx(expected, abs=1e-6)
    assert 0 < result["confidence"] <= 1


@pytest.mark.asyncio
async def test_transcribe_audio_no_key(monkeypatch):
    monkeypatch.setattr(
        "app.engines.speech_understanding.get_settings",
        lambda: SimpleNamespace(openai_api_key=""),
    )
    with pytest.raises(RuntimeError):
        await transcribe_audio(b"x", "a.m4a", [])


def test_prompt_keeps_new_character_names():
    """새 이름 유지 규칙이 템플릿에 포함되는지 확인."""
    assert "목록에 없는 새 이름" in DEFAULT_POSTPROCESS_TEMPLATE
    assert "들린 그대로" in DEFAULT_POSTPROCESS_TEMPLATE
    assert "등장인물 이름을 위 목록과 매칭하여 올바르게 표기합니다." not in DEFAULT_POSTPROCESS_TEMPLATE


@pytest.mark.asyncio
async def test_rendered_prompt_carries_new_name_rule(db_session):
    """렌더링된 프롬프트에 새 이름 유지 규칙이 실려 나가는지 확인."""
    canned = json.dumps({
        "cleaned_text": "토끼 토토가 나왔어",
        "intent": "새 친구 소개",
        "key_elements": ["토토"],
        "emotion": "joy",
        "confidence": 0.9,
    })
    adapter = MockAdapter(canned)
    router = LLMRouter(adapters={"mock": adapter}, default="mock")
    intent, _ = await understand_speech(
        db_session,
        router,
        transcript="토끼 토토가 나왔어",
        child_age=5,
        character_names=["핑핑"],
    )
    call = adapter.calls[0]
    assert "목록에 없는 새 이름" in call["system"]
    assert "핑핑" in call["system"]
    assert "토토" in intent.cleaned_text


def test_ensure_prompt_reactivates_on_template_drift(db_session):
    """active 템플릿이 낡았으면 새 버전을 등록·활성화한다."""
    from app.engines.prompts import PromptService

    svc = PromptService(db_session)
    stale = svc.register(ENGINE_NAME, PROMPT_NAME, "낡은 템플릿", changelog="stale")
    svc.activate(ENGINE_NAME, PROMPT_NAME, stale.version)

    fresh = ensure_prompt(db_session)

    assert fresh.version > stale.version
    assert fresh.is_active is True
    assert fresh.template == DEFAULT_POSTPROCESS_TEMPLATE
