"""이야기 아웃라인(기·승·전·결) 생성 엔진."""

import json
from dataclasses import dataclass

from app.engines.llm_router import LLMRouter  # noqa: F401  (타입 참고용)
from app.engines.prompts import PromptNotFoundError, PromptService
from app.models.ops import PromptVersion

ENGINE_NAME = "outline"
PROMPT_NAME = "outline_ko"

OUTLINE_PROMPT = """당신은 3~9세 어린이를 위한 따뜻하고 희망적인 그림책 이야기 뼈대(아웃라인)를 만드는 전문가입니다.

아이의 그림 요약: {{artwork_summary}}
아이가 한 이야기: {{speech_text}}
아이 나이: {{child_age}}세
기존 등장인물: {{bible_characters}}

규칙:
- 3~9세 어린이 그림책의 이야기 뼈대를 만듭니다.
- 기(발단)·승(전개)·전(위기/전환)·결(결말) 정확히 4개 챕터를 만듭니다.
- 각 챕터에 아이가 고를 수 있는 선택지를 정확히 {{option_count}}개 붙입니다.
- 선택지 label은 동사 중심 12자 이내 한국어 질문/제안으로 씁니다. (예: "같이 놀자고 해볼까?")
- 선택지 emoji는 이모지 1개만 넣습니다.
- 선택지들은 서로 뚜렷이 다른 방향이어야 합니다. 같은 결말로 수렴하는 선택지는 금지합니다.
- 아동 안전: 무서움·폭력·죽음·공포·유혈 표현을 절대 넣지 않고, 따뜻하고 희망적으로 씁니다.
- 아이 입력(그림·발화)을 반드시 존중하고 등장인물 이름을 바꾸지 않습니다.
- title은 8자 이내, summary는 2문장 이내로 씁니다.

반드시 아래 JSON 스키마로만 응답하세요:
{
  "chapters": [
    {"index": 0, "title": "만남", "summary": "…", "beat": "기",
     "options": [{"id": "a", "label": "같이 놀자고 해볼까?", "emoji": "🤝"}]}
  ]
}

JSON만 출력하고 다른 텍스트는 없어야 합니다."""


class OutlineGenerationError(Exception):
    """아웃라인 생성 오류."""


def ensure_prompt(db) -> PromptVersion:
    """아웃라인 프롬프트 보장(멱등). 템플릿이 바뀌면 새 버전을 등록·활성화한다."""
    svc = PromptService(db)
    try:
        pv = svc.get_active(ENGINE_NAME, PROMPT_NAME)
        if pv.template == OUTLINE_PROMPT:
            return pv
    except PromptNotFoundError:
        pass
    new_pv = svc.register(
        ENGINE_NAME,
        PROMPT_NAME,
        OUTLINE_PROMPT,
        changelog="아웃라인 기승전결 + 챕터 선택지 초기 버전",
    )
    return svc.activate(ENGINE_NAME, PROMPT_NAME, new_pv.version)


BEATS = ["기", "승", "전", "결"]
OPTION_IDS = ["a", "b", "c", "d"]


@dataclass
class OutlineChapter:
    """아웃라인 챕터 1개."""

    index: int
    title: str
    summary: str
    beat: str
    options: list[dict]


@dataclass
class Outline:
    """아웃라인 전체."""

    chapters: list[OutlineChapter]


def option_count_for_age(child_age: int) -> int:
    """3~5세는 선택지 2개, 6세 이상은 3개."""
    return 2 if child_age <= 5 else 3


def _normalize_chapters(payload: dict, option_count: int) -> list[OutlineChapter]:
    """LLM JSON을 계약 형태(4챕터·기승전결·선택지)로 정규화한다."""
    chapters_raw = payload.get("chapters")
    if not isinstance(chapters_raw, list) or len(chapters_raw) == 0:
        raise OutlineGenerationError("chapters가 없거나 비어 있습니다.")

    chapters: list[OutlineChapter] = []

    for pos, item in enumerate(chapters_raw[:4]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        summary = str(item.get("summary") or "").strip()
        beat = BEATS[pos]

        options_raw = item.get("options")
        options: list[dict] = []
        if isinstance(options_raw, list):
            for i, opt in enumerate(options_raw):
                if not isinstance(opt, dict):
                    continue
                fallback_id = OPTION_IDS[i] if i < len(OPTION_IDS) else f"o{i}"
                opt_id = str(opt.get("id") or fallback_id)
                label = str(opt.get("label") or "").strip()
                emoji = str(opt.get("emoji") or "✨")
                if label:
                    options.append({"id": opt_id, "label": label, "emoji": emoji})
                if len(options) >= option_count:
                    break

        if len(options) == 0:
            raise OutlineGenerationError(f"챕터 {pos + 1}에 선택지가 없습니다.")

        chapters.append(
            OutlineChapter(
                index=pos,
                title=title,
                summary=summary,
                beat=beat,
                options=options,
            )
        )

    if len(chapters) < 4:
        raise OutlineGenerationError("4개 챕터가 모두 생성되지 않았습니다.")

    return chapters


async def generate_outline(
    db,
    router,
    *,
    project,
    child_age: int,
    artwork_summary: str,
    speech_text: str,
    bible_characters: list[dict],
) -> Outline:
    """그림 요약·아이 발화·기존 캐릭터로 기승전결 아웃라인을 생성한다.

    JSON 파싱/정규화 실패 시 1회 재시도하며, 재실패 시 OutlineGenerationError.
    """
    ensure_prompt(db)
    svc = PromptService(db)
    option_count = option_count_for_age(child_age)

    character_names = ", ".join(
        str(c.get("name"))
        for c in (bible_characters or [])
        if isinstance(c, dict) and c.get("name")
    )

    variables = {
        "artwork_summary": artwork_summary or "(없음)",
        "speech_text": speech_text or "(없음)",
        "child_age": str(child_age),
        "bible_characters": character_names or "(없음)",
        "option_count": str(option_count),
    }

    rendered, _pv = svc.get_rendered(ENGINE_NAME, PROMPT_NAME, variables)
    user_msg = f"그림: {artwork_summary or '(없음)'}\n아이 이야기: {speech_text or '(없음)'}"

    async def _call() -> str:
        result = await router.complete(
            system=rendered,
            user=user_msg,
            temperature=0.7,
            json_mode=True,
        )
        return result.text

    text = await _call()
    try:
        chapters = _normalize_chapters(json.loads(text), option_count)
    except (json.JSONDecodeError, TypeError, AttributeError, OutlineGenerationError):
        text = await _call()
        try:
            chapters = _normalize_chapters(json.loads(text), option_count)
        except (json.JSONDecodeError, TypeError, AttributeError, OutlineGenerationError):
            raise OutlineGenerationError("Failed to generate outline after retry")

    return Outline(chapters=chapters)


def to_response_dict(outline: Outline, status: str) -> dict:
    """프런트 계약 형태로 직렬화한다."""
    return {
        "status": status,
        "chapters": [
            {
                "index": c.index,
                "title": c.title,
                "summary": c.summary,
                "beat": c.beat,
                "options": c.options,
            }
            for c in outline.chapters
        ],
    }
