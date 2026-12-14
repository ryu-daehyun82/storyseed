"""로컬 Whisper(mlx-whisper) STT 엔진 — 아이 음성을 기기 밖으로 내보내지 않는다.

Apple Silicon(MPS/Metal)에서 mlx-whisper로 동작한다. mlx가 없는 환경(CI, Linux)에서도
이 모듈 자체는 import 가능해야 하므로 mlx_whisper는 항상 함수 내부에서 지연 import한다.
"""

import asyncio
import logging
import math
import os
import tempfile
import threading

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class LocalSTTError(Exception):
    """로컬 STT 처리 실패."""


_load_lock = threading.Lock()
_warmed = False
_infer_lock = asyncio.Lock()  # MLX Metal 추론을 직렬화 — 워커가 잡 2개를 동시에 돌리므로


def _resolve_model_repo() -> str:
    """설정에서 사용할 HuggingFace 모델 repo id를 반환한다."""
    return get_settings().stt_local_model


def load_model() -> None:
    """모델을 메모리에 적재한다(멱등).

    mlx_whisper는 내부적으로 로드된 모델을 LRU 캐시하므로 여기서는 캐시를 채우는 역할만 한다.
    예외는 호출자가 폴백 여부를 판단하도록 그대로 전파한다.
    """
    global _warmed
    if _warmed:
        return
    with _load_lock:
        if _warmed:
            return
        from mlx_whisper.load_models import load_model as _load

        _load(_resolve_model_repo())
        _warmed = True
        logger.info("로컬 STT 모델 적재 완료: %s", _resolve_model_repo())


def _transcribe_sync(audio_bytes: bytes, filename: str, character_names: list[str]) -> dict:
    """블로킹 전사. 별도 스레드에서 호출된다."""
    import mlx_whisper

    suffix = "." + (filename.rsplit(".", 1)[-1] if "." in filename else "webm")
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_file:
        tmp_file.write(audio_bytes)
        tmp_path = tmp_file.name

    try:
        kwargs: dict = {
            "path_or_hf_repo": _resolve_model_repo(),
            "language": "ko",
            "temperature": 0.0,
            "condition_on_previous_text": False,
        }
        # 등장인물 이름을 initial prompt로 주입해 고유명사 인식률을 높인다(OpenAI 경로와 동일 전략).
        if character_names:
            kwargs["initial_prompt"] = "등장인물 이름: " + ", ".join(character_names)

        result = mlx_whisper.transcribe(tmp_path, **kwargs)
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass

    segments = result.get("segments") or []
    confidence: float | None = None
    if segments:
        # OpenAI 경로와 동일하게 "지수의 평균"으로 계산해야 두 엔진의 confidence가 비교 가능하다.
        seg_confidences = [math.exp(seg.get("avg_logprob", 0.0)) for seg in segments]
        confidence = min(1.0, max(0.0, sum(seg_confidences) / len(seg_confidences)))

    duration: float | None = None
    if segments:
        last_end = segments[-1].get("end")
        if last_end is not None:
            duration = float(last_end)

    return {
        "text": (result.get("text") or "").strip(),
        "language": result.get("language"),
        "duration": duration,
        "confidence": confidence,
    }


async def transcribe_local(audio_bytes: bytes, filename: str, character_names: list[str]) -> dict:
    """로컬 Whisper로 오디오를 전사한다. 반환 스키마는 OpenAI 경로와 동일하다.

    동시 호출은 직렬화된다(MLX는 다중 스레드 동시 추론을 보장하지 않는다).
    """
    if not audio_bytes:
        raise LocalSTTError("빈 오디오")

    try:
        async with _infer_lock:
            await asyncio.to_thread(load_model)
            return await asyncio.to_thread(_transcribe_sync, audio_bytes, filename, character_names)
    except LocalSTTError:
        raise
    except Exception as exc:
        raise LocalSTTError(str(exc)) from exc


async def warmup() -> None:
    """워커 기동 시 선택적 예열. 실패해도 예외를 삼킨다(기동을 막지 않는다)."""
    try:
        await asyncio.to_thread(load_model)
    except Exception as exc:
        logger.warning("로컬 STT 예열 실패 — 첫 요청 시 재시도한다: %s", exc)
