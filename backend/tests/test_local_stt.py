"""로컬 Whisper STT 및 OpenAI 폴백 테스트.

핵심: 로컬 STT가 어떤 이유로 실패하든 OpenAI whisper-1로 폴백해
책 생성 파이프라인이 죽지 않아야 한다.
"""

import inspect
import math
import sys
import types
from types import SimpleNamespace

import pytest

from app.engines import local_stt, speech_understanding


def _settings(**kw):
    """get_settings() 대체용 가짜 설정."""
    base = {
        "stt_provider": "local",
        "stt_local_model": "mlx-community/whisper-large-v3-turbo",
        "openai_api_key": "test-key",
    }
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture(autouse=True)
def _reset_warm():
    """모듈 전역 _warmed 를 테스트마다 초기화한다."""
    local_stt._warmed = False
    yield
    local_stt._warmed = False


def test_transcribe_sync_parses_result(monkeypatch):
    fake = types.ModuleType("mlx_whisper")
    captured = {}

    def _t(path, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return {
            "text": "  해님이랑 달님이랑 친구야  ",
            "language": "ko",
            "segments": [{"avg_logprob": -0.1, "end": 3.0}, {"avg_logprob": -0.3, "end": 7.5}],
        }

    fake.transcribe = _t
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    monkeypatch.setattr(local_stt, "get_settings", lambda: _settings())
    out = local_stt._transcribe_sync(b"audio-bytes", "voice.m4a", ["핑핑"])
    assert out["text"] == "해님이랑 달님이랑 친구야"
    assert out["language"] == "ko"
    assert out["duration"] == pytest.approx(7.5)
    assert out["confidence"] == pytest.approx((math.exp(-0.1) + math.exp(-0.3)) / 2, abs=1e-6)
    assert captured["path"].endswith(".m4a")
    assert captured["path_or_hf_repo"] == "mlx-community/whisper-large-v3-turbo"
    assert captured["language"] == "ko"
    assert "핑핑" in captured["initial_prompt"]


def test_transcribe_sync_extension_fallback(monkeypatch):
    fake = types.ModuleType("mlx_whisper")
    captured = {}

    def _t(path, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return {
            "text": "  해님이랑 달님이랑 친구야  ",
            "language": "ko",
            "segments": [{"avg_logprob": -0.1, "end": 3.0}, {"avg_logprob": -0.3, "end": 7.5}],
        }

    fake.transcribe = _t
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    monkeypatch.setattr(local_stt, "get_settings", lambda: _settings())
    out = local_stt._transcribe_sync(b"audio-bytes", "voice", ["핑핑"])
    assert out["text"] == "해님이랑 달님이랑 친구야"
    assert captured["path"].endswith(".webm")


@pytest.mark.asyncio
async def test_transcribe_local_rejects_empty_audio():
    with pytest.raises(local_stt.LocalSTTError):
        await local_stt.transcribe_local(b"", "a.m4a", [])


@pytest.mark.asyncio
async def test_transcribe_local_wraps_errors(monkeypatch):
    def _boom():
        raise RuntimeError("mlx 없음")

    monkeypatch.setattr(local_stt, "load_model", _boom)
    with pytest.raises(local_stt.LocalSTTError):
        await local_stt.transcribe_local(b"audio", "a.m4a", [])


@pytest.mark.asyncio
async def test_warmup_swallows_errors(monkeypatch):
    def _boom():
        raise RuntimeError("mlx 없음")

    monkeypatch.setattr(local_stt, "load_model", _boom)
    await local_stt.warmup()


@pytest.mark.asyncio
async def test_dispatcher_uses_openai_when_provider_openai(monkeypatch):
    monkeypatch.setattr(speech_understanding, "get_settings", lambda: _settings(stt_provider="openai"))
    local_calls = []

    async def _local(*args, **kwargs):
        local_calls.append(args)
        return {"text": "local"}

    monkeypatch.setattr(local_stt, "transcribe_local", _local)

    async def _openai(*args, **kwargs):
        return {"text": "openai-result", "language": "ko", "duration": None, "confidence": None}

    monkeypatch.setattr(speech_understanding, "transcribe_audio_openai", _openai)
    result = await speech_understanding.transcribe_audio(b"b", "voice.m4a", [])
    assert result["text"] == "openai-result"
    assert local_calls == []


@pytest.mark.asyncio
async def test_dispatcher_uses_local_when_provider_local(monkeypatch):
    monkeypatch.setattr(speech_understanding, "get_settings", lambda: _settings(stt_provider="local"))

    async def _local(*args, **kwargs):
        return {"text": "local-result", "language": "ko", "duration": 3.0, "confidence": 0.9}

    monkeypatch.setattr(local_stt, "transcribe_local", _local)
    openai_calls = []

    async def _openai(*args, **kwargs):
        openai_calls.append(args)
        return {"text": "openai"}

    monkeypatch.setattr(speech_understanding, "transcribe_audio_openai", _openai)
    result = await speech_understanding.transcribe_audio(b"b", "voice.m4a", [])
    assert result["text"] == "local-result"
    assert openai_calls == []


@pytest.mark.asyncio
async def test_dispatcher_falls_back_to_openai_on_local_error(monkeypatch):
    """가장 중요한 테스트 — 로컬 실패 시 OpenAI로 폴백한다."""
    monkeypatch.setattr(speech_understanding, "get_settings", lambda: _settings(stt_provider="local"))

    async def _local(*args, **kwargs):
        raise local_stt.LocalSTTError("모델 적재 실패")

    monkeypatch.setattr(local_stt, "transcribe_local", _local)

    async def _openai(*args, **kwargs):
        return {"text": "fallback-ok", "language": "ko", "duration": None, "confidence": None}

    monkeypatch.setattr(speech_understanding, "transcribe_audio_openai", _openai)
    result = await speech_understanding.transcribe_audio(b"b", "voice.m4a", [])
    assert result["text"] == "fallback-ok"


@pytest.mark.asyncio
async def test_dispatcher_falls_back_on_empty_local_transcript(monkeypatch):
    monkeypatch.setattr(speech_understanding, "get_settings", lambda: _settings(stt_provider="local"))

    async def _local(*args, **kwargs):
        return {"text": "   "}

    monkeypatch.setattr(local_stt, "transcribe_local", _local)

    async def _openai(*args, **kwargs):
        return {"text": "fallback-ok"}

    monkeypatch.setattr(speech_understanding, "transcribe_audio_openai", _openai)
    result = await speech_understanding.transcribe_audio(b"b", "voice.m4a", [])
    assert result["text"] == "fallback-ok"


@pytest.mark.asyncio
async def test_dispatcher_falls_back_when_local_module_missing(monkeypatch):
    """mlx 미설치 환경(ImportError)에서도 폴백한다."""
    monkeypatch.setattr(speech_understanding, "get_settings", lambda: _settings(stt_provider="local"))

    def _boom():
        raise ImportError("No module named 'mlx_whisper'")

    monkeypatch.setattr(local_stt, "load_model", _boom)

    async def _openai(*args, **kwargs):
        return {"text": "fallback-ok"}

    monkeypatch.setattr(speech_understanding, "transcribe_audio_openai", _openai)
    result = await speech_understanding.transcribe_audio(b"b", "voice.m4a", [])
    assert result["text"] == "fallback-ok"


@pytest.mark.asyncio
async def test_transcribe_audio_backward_compatible_signature(monkeypatch):
    """기존 호출부 인터페이스(하위호환)가 유지되어야 한다."""
    monkeypatch.setattr(speech_understanding, "get_settings", lambda: _settings(stt_provider="openai"))

    async def _openai(*args, **kwargs):
        return {"text": "ok", "language": "ko", "duration": 1.0, "confidence": 0.8}

    monkeypatch.setattr(speech_understanding, "transcribe_audio_openai", _openai)
    result = await speech_understanding.transcribe_audio(b"bytes", "voice.m4a", ["핑핑"])
    assert set(result.keys()) == {"text", "language", "duration", "confidence"}
    assert list(inspect.signature(speech_understanding.transcribe_audio).parameters) == [
        "audio_bytes",
        "filename",
        "character_names",
    ]
