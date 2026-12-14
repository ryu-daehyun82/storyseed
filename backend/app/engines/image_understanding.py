import json
import base64
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings
from app.engines.llm_router import LLMResult, MODEL_PRICES
from app.engines.prompts import PromptService, PromptNotFoundError


class ImageUnderstandingError(Exception):
    """Base exception for image understanding failures."""
    pass


class EvaluationLeakError(ImageUnderstandingError):
    """Raised when evaluative language is detected in analysis."""
    pass


DEFAULT_ANALYZE_TEMPLATE = """당신은 3~9세 아이가 그린 그림을 분석하는 전문가입니다.

지침:
(a) 아이 그림은 비정형·추상적 표현임을 전제하고 분석합니다.
(b) 객체는 후보와 확률(confidence 0~1)로만 제시하며, 단정하지 않습니다.
(c) 그림 실력에 대한 평가·점수·칭찬·비판 표현을 절대 금지합니다. "잘 그렸다", "못 그렸다", "서툴다" 같은 표현을 사용하지 않습니다.
(d) 아이가 의도했을 상상을 존중하고, 있는 그대로 관찰만 기술합니다.

반드시 아래 JSON 스키마로만 응답하세요:
{
  "objects": [
    {
      "label": "객체명",
      "confidence": 0.0
    }
  ],
  "colors": ["색상1", "색상2"],
  "mood": "그림의 전체적인 분위기",
  "scene_guess": "장면에 대한 추측",
  "style_fingerprint": {
    "line_weight": "thin|medium|thick",
    "coloring_style": "crayon|pencil|marker|paint|digital|mixed",
    "fill_pattern": "full|partial|outline",
    "palette": ["색상1", "색상2"]
  },
  "safety_flags": []
}
"""

ENGINE_NAME = "image_understanding"
PROMPT_NAME = "analyze_ko"

EVALUATIVE_TERMS = [
    "잘 그렸",
    "못 그렸",
    "잘그렸",
    "못그렸",
    "서툴",
    "실력이",
    "솜씨",
    "수준이 낮",
    "수준이 높",
    "어설프",
    "뛰어난 그림",
    "훌륭한 그림",
]

LINE_WEIGHT_PROMPTS = {
    "thin": "가늘고 섬세한 선",
    "medium": "보통 굵기의 선",
    "thick": "굵고 자신있는 선",
}

COLORING_STYLE_PROMPTS = {
    "crayon": "크레용 질감",
    "pencil": "색연필 질감",
    "marker": "마커 질감",
    "paint": "물감 질감",
    "digital": "디지털 채색 느낌",
    "mixed": "여러 재료를 섞은 질감",
}

FILL_PATTERN_PROMPTS = {
    "full": "면을 꼼꼼히 채운 채색",
    "partial": "부분적으로 채운 채색",
    "outline": "윤곽선 위주의 표현",
}


def ensure_prompt(db: Any) -> Any:
    """Ensure the analyze_ko prompt exists and is active."""
    svc = PromptService(db)
    try:
        return svc.get_active(ENGINE_NAME, PROMPT_NAME)
    except PromptNotFoundError:
        pv = svc.register(
            ENGINE_NAME,
            PROMPT_NAME,
            DEFAULT_ANALYZE_TEMPLATE,
            changelog="initial",
            model_hint="gpt-4o",
        )
        return svc.activate(ENGINE_NAME, PROMPT_NAME, pv.version)


async def call_vision(
    image_bytes: bytes, system: str, model: str = "gpt-4o"
) -> LLMResult:
    """Call OpenAI vision API with image and system prompt."""
    api_key = get_settings().openai_api_key
    if not api_key:
        raise ImageUnderstandingError("OpenAI API key not configured")

    b64 = base64.b64encode(image_bytes).decode("ascii")

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    }
                ],
            },
        ],
        "response_format": {"type": "json_object"},
        "max_tokens": 1024,
        "temperature": 0.2,
    }

    start_time = time.perf_counter()
    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(
            "https://api.openai.com/v1/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
        )
        response.raise_for_status()
        data = response.json()

    latency_ms = int((time.perf_counter() - start_time) * 1000)

    text = data["choices"][0]["message"]["content"]
    prompt_tokens = data["usage"]["prompt_tokens"]
    completion_tokens = data["usage"]["completion_tokens"]

    in_price, out_price = MODEL_PRICES.get(model, (0.0, 0.0))
    cost_usd = prompt_tokens * in_price + completion_tokens * out_price

    return LLMResult(
        text=text,
        model=model,
        tokens_in=prompt_tokens,
        tokens_out=completion_tokens,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
    )


def assert_no_evaluation(analysis: dict) -> None:
    """Check for evaluative language in analysis output."""
    serialized = json.dumps(analysis, ensure_ascii=False)
    for term in EVALUATIVE_TERMS:
        if term in serialized:
            raise EvaluationLeakError(f"evaluative term detected: {term}")


def style_fingerprint_to_prompt(fp: dict) -> str:
    """Convert style fingerprint to human-readable description."""
    if not isinstance(fp, dict):
        return ""

    parts = []

    line_weight = fp.get("line_weight")
    if line_weight in LINE_WEIGHT_PROMPTS:
        parts.append(LINE_WEIGHT_PROMPTS[line_weight])

    coloring_style = fp.get("coloring_style")
    if coloring_style in COLORING_STYLE_PROMPTS:
        parts.append(COLORING_STYLE_PROMPTS[coloring_style])

    fill_pattern = fp.get("fill_pattern")
    if fill_pattern in FILL_PATTERN_PROMPTS:
        parts.append(FILL_PATTERN_PROMPTS[fill_pattern])

    palette = fp.get("palette")
    if isinstance(palette, list) and palette:
        palette_str = ", ".join(str(c) for c in palette if isinstance(c, str))
        if palette_str:
            parts.append(f"주요 색상: {palette_str}")

    return ", ".join(parts)


@dataclass
class ArtworkAnalysis:
    """Structured analysis of a child's artwork."""

    objects: list = field(default_factory=list)
    colors: list = field(default_factory=list)
    mood: str = ""
    scene_guess: str = ""
    style_fingerprint: dict = field(default_factory=dict)
    safety_flags: list = field(default_factory=list)

    @classmethod
    def from_llm_json(cls, data: dict) -> "ArtworkAnalysis":
        """Create ArtworkAnalysis from LLM JSON response with safe defaults."""
        objects = data.get("objects", [])
        if not isinstance(objects, list):
            objects = []

        colors = data.get("colors", [])
        if not isinstance(colors, list):
            colors = []

        mood = data.get("mood", "")
        if not isinstance(mood, str):
            mood = ""

        scene_guess = data.get("scene_guess", "")
        if not isinstance(scene_guess, str):
            scene_guess = ""

        style_fingerprint = data.get("style_fingerprint", {})
        if not isinstance(style_fingerprint, dict):
            style_fingerprint = {}

        safety_flags = data.get("safety_flags", [])
        if not isinstance(safety_flags, list):
            safety_flags = []

        return cls(
            objects=objects,
            colors=colors,
            mood=mood,
            scene_guess=scene_guess,
            style_fingerprint=style_fingerprint,
            safety_flags=safety_flags,
        )


async def understand_artwork(
    db: Any, image_bytes: bytes, *, vision_call=call_vision
) -> tuple[ArtworkAnalysis, LLMResult]:
    """Analyze a child's artwork via vision API."""
    pv = ensure_prompt(db)
    result = await vision_call(image_bytes, pv.template)

    try:
        data = json.loads(result.text)
    except (json.JSONDecodeError, TypeError):
        result = await vision_call(image_bytes, pv.template)
        try:
            data = json.loads(result.text)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ImageUnderstandingError(
                "vision response is not valid JSON after retry"
            ) from exc

    if not isinstance(data, dict):
        raise ImageUnderstandingError("vision response JSON is not an object")

    assert_no_evaluation(data)

    return ArtworkAnalysis.from_llm_json(data), result
