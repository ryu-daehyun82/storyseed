"""음성 이해 엔진: 어린이 음성 전사를 후처리하고 의도·감정·핵심 요소를 추출합니다."""

import json
import logging
import math
from dataclasses import dataclass

import httpx

from app.core.config import get_settings
from app.engines.llm_router import LLMResult, LLMRouter
from app.engines.prompts import PromptNotFoundError, PromptService
from app.models.ops import PromptVersion

logger = logging.getLogger(__name__)

ENGINE_NAME = "speech_understanding"
PROMPT_NAME = "postprocess_ko"

DEFAULT_POSTPROCESS_TEMPLATE = """당신은 3-9세 어린이가 구술한 음성 전사를 후처리하는 전문가입니다.

아이의 나이와 언어 발달 단계에 맞게 다음 지침을 따르세요:

나이별 처리 가이드:
- 3-5세: 옹알이와 의성어를 관대하게 해석합니다. 짧은 단편 발화도 허용합니다. 발음이 부정확해도 의미를 파악하려 노력합니다.
- 6-7세: 문장 단위로 해석하며, 조사 오류는 문맥에 맞게 보정합니다. 반복과 필러를 제거하되 의미는 보존합니다.
- 8-9세: 문법과 어휘가 거의 정확하므로 최소한의 개입만 합니다. 주로 발음 실수와 반복을 정정합니다.

작업 지침:
1. 음성 전사: "{{transcript}}"
2. 아이 나이: {{child_age}}세
3. 등장인물 목록: {{character_names}}

다음 작업을 수행하세요:
- 발음 오류를 문맥에 맞게 수정합니다.
- 반복과 필러 표현(음음, 어, 그 등)을 제거하면서 의미는 보존합니다.
- 등장인물 이름 처리 규칙(매우 중요):
  * 목록에 있는 이름은 발음 오류를 교정해 목록 표기로 통일합니다. (예: 목록 "핑핑", 전사 "핀핑" → "핑핑")
  * 목록에 없는 새 이름은 절대 기존 이름으로 바꾸지 말고 들린 그대로 유지합니다. 새 친구가 등장하는 것은 자연스러운 일입니다. (예: 목록 ["핑핑"], 전사 "토끼 토토" → "토토"를 그대로 둡니다. 절대 "핑핑"으로 치환하지 마세요.)
  * 판단이 애매하면 바꾸지 말고 들린 그대로 두세요.
- 아이의 의도, 핵심 스토리 요소, 감정을 추출합니다.

출력은 다음 JSON 스키마만 포함하세요:
{
  "cleaned_text": "정제된 전사 텍스트",
  "intent": "아이의 의도 또는 이야기 주제",
  "key_elements": ["핵심 요소1", "핵심 요소2"],
  "emotion": "감지된 감정 (예: joy, sadness, fear, anger, neutral)",
  "confidence": 0.0부터 1.0 사이의 신뢰도
}

JSON만 출력하고 다른 텍스트는 없어야 합니다."""


class SpeechUnderstandingError(Exception):
    """음성 이해 엔진 오류."""


def ensure_prompt(db) -> PromptVersion:
    """음성 이해 프롬프트 보장(멱등).

    active 템플릿이 DEFAULT_POSTPROCESS_TEMPLATE와 다르면 새 버전을
    register(버전 자동 증가)하고 activate한다. 동일하면 재등록하지 않는다.
    """
    svc = PromptService(db)
    try:
        pv = svc.get_active(ENGINE_NAME, PROMPT_NAME)
        if pv.template == DEFAULT_POSTPROCESS_TEMPLATE:
            return pv
    except PromptNotFoundError:
        pass
    new_pv = svc.register(
        ENGINE_NAME,
        PROMPT_NAME,
        DEFAULT_POSTPROCESS_TEMPLATE,
        changelog="새 캐릭터 이름 보존 규칙 추가",
    )
    return svc.activate(ENGINE_NAME, PROMPT_NAME, new_pv.version)


async def transcribe_audio_openai(
    audio_bytes: bytes,
    filename: str,
    character_names: list[str],
) -> dict:
    """OpenAI Whisper API를 사용하여 오디오를 전사합니다.

    캐릭터 이름들을 Whisper initial prompt로 주입해 고유명사 인식률을 높입니다.

    Returns:
        {"text": str, "language": str | None, "duration": float | None, "confidence": float | None}
    """
    api_key = get_settings().openai_api_key
    if not api_key:
        raise RuntimeError("OpenAI API key is not configured")

    data_payload: dict = {
        "model": "whisper-1",
        "response_format": "verbose_json",
    }

    if character_names:
        data_payload["prompt"] = f"등장인물 이름: {', '.join(character_names)}"

    async with httpx.AsyncClient() as client:
        response = await client.post(
            "https://api.openai.com/v1/audio/transcriptions",
            files={"file": (filename, audio_bytes)},
            data=data_payload,
            headers={"Authorization": f"Bearer {api_key}"},
        )
        response.raise_for_status()
        data = response.json()

    segments = data.get("segments") or []
    confidence: float | None = None
    if segments:
        seg_confidences = [math.exp(seg.get("avg_logprob", 0.0)) for seg in segments]
        confidence = min(1.0, max(0.0, sum(seg_confidences) / len(seg_confidences)))

    return {
        "text": data.get("text", ""),
        "language": data.get("language"),
        "duration": data.get("duration"),
        "confidence": confidence,
    }


async def transcribe_audio(
    audio_bytes: bytes,
    filename: str,
    character_names: list[str],
) -> dict:
    """설정에 따라 로컬 Whisper 또는 OpenAI Whisper로 오디오를 전사합니다.

    STT_PROVIDER=local 이면 로컬 Whisper를 먼저 시도하고, 어떤 이유로든 실패하면
    (mlx 미설치·모델 적재 실패·메모리 부족·빈 전사 등) OpenAI Whisper로 자동 폴백합니다.
    책 생성 파이프라인 전체가 로컬 STT 때문에 죽지 않도록 보장하는 것이 목적입니다.

    Returns:
        {"text": str, "language": str | None, "duration": float | None, "confidence": float | None}
    """
    # getattr 기본값 — stt_provider가 없는 구형 설정 스텁에서도 OpenAI 경로로 안전하게 동작한다.
    provider = (getattr(get_settings(), "stt_provider", None) or "openai").strip().lower()

    if provider != "local":
        return await transcribe_audio_openai(audio_bytes, filename, character_names)

    try:
        # mlx가 없는 환경에서도 이 모듈을 import할 수 있도록 함수 내부에서 import한다.
        # ImportError도 아래 except가 받아 OpenAI 폴백으로 이어진다.
        from app.engines.local_stt import LocalSTTError, transcribe_local

        result = await transcribe_local(audio_bytes, filename, character_names)
        if not (result.get("text") or "").strip():
            raise LocalSTTError("로컬 전사 결과가 비어 있음")
        return result
    except Exception as exc:
        logger.warning("로컬 STT 실패 — OpenAI Whisper로 폴백합니다: %s", exc)
        return await transcribe_audio_openai(audio_bytes, filename, character_names)


@dataclass
class SpeechIntent:
    """음성 이해 결과."""

    cleaned_text: str
    intent: str
    key_elements: list[str]
    emotion: str
    confidence: float

    @classmethod
    def from_llm_json(cls, payload: dict) -> "SpeechIntent":
        """LLM JSON 응답에서 SpeechIntent를 생성합니다(누락 키 안전 기본값)."""
        cleaned_text = payload.get("cleaned_text", "")
        if not isinstance(cleaned_text, str):
            cleaned_text = ""

        intent = payload.get("intent", "")
        if not isinstance(intent, str):
            intent = ""

        emotion = payload.get("emotion", "")
        if not isinstance(emotion, str):
            emotion = ""

        key_elements = payload.get("key_elements", [])
        if not isinstance(key_elements, list):
            key_elements = []
        else:
            key_elements = [str(item) for item in key_elements]

        confidence = payload.get("confidence", 0.0)
        try:
            confidence = float(confidence)
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = min(1.0, max(0.0, confidence))

        return cls(
            cleaned_text=cleaned_text,
            intent=intent,
            key_elements=key_elements,
            emotion=emotion,
            confidence=confidence,
        )


async def understand_speech(
    db,
    router: LLMRouter,
    transcript: str,
    child_age: int,
    character_names: list[str],
) -> tuple[SpeechIntent, LLMResult]:
    """음성 전사를 이해하고 의도·핵심 요소·감정을 추출합니다.

    JSON 파싱 실패 시 동일 호출로 1회 재시도하며, 재실패 시
    SpeechUnderstandingError를 발생시킵니다.
    """
    ensure_prompt(db)
    svc = PromptService(db)
    rendered, _pv = svc.get_rendered(
        ENGINE_NAME,
        PROMPT_NAME,
        {
            "transcript": transcript,
            "child_age": str(child_age),
            "character_names": ", ".join(character_names),
        },
    )

    result = await router.complete(
        system=rendered,
        user=transcript,
        temperature=0.2,
        json_mode=True,
    )

    try:
        parsed = json.loads(result.text)
    except json.JSONDecodeError:
        result = await router.complete(
            system=rendered,
            user=transcript,
            temperature=0.2,
            json_mode=True,
        )
        try:
            parsed = json.loads(result.text)
        except json.JSONDecodeError:
            raise SpeechUnderstandingError(
                "Failed to parse speech understanding JSON after retry"
            )

    return SpeechIntent.from_llm_json(parsed), result
