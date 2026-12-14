"""긴 텍스트 압축 엔진: 부모가 받아적은 긴 메모/일기를 이야기 재료로 압축합니다.

파이프라인: 긴 텍스트 → 청크 분할 → 청크별 구조화 요약(순차; 청크 8개 초과 시 병렬 3) → 병합 → 이야기 재료 요약(2천 자 이내)

핵심 원칙: 아이가 실제로 한 말(child_quotes)은 어떤 단계에서도 요약·삭제하지 않습니다.
"""

import asyncio
import json
import re

from app.engines.llm_router import LLMRouter
from app.engines.prompts import PromptNotFoundError, PromptService
from app.models.ops import PromptVersion

ENGINE_NAME = "text_compress"
PROMPT_NAME = "chunk_summary_ko"

# 청크 요약 LLM 호출 동시 실행 상한(rate limit 보호)
MAX_CONCURRENT_CHUNKS = 3
# 이 개수 이하면 순차 처리(직전 청크 events를 넘겨 중복 억제), 초과하면 병렬 3으로 폴백
SEQUENTIAL_MAX_CHUNKS = 8
# 프롬프트에 실어 보낼 직전 events 최대 개수
PREVIOUS_EVENTS_LIMIT = 12

CHUNK_SUMMARY_PROMPT = """당신은 부모가 적어둔 아이 이야기 메모의 한 조각을 구조화 요약하는 전문가입니다.

다음 규칙을 반드시 따르세요:
- 아이가 실제로 한 말(대사·표현)은 요약하지 말고 child_quotes에 원문 그대로 보존하세요. 아이의 말을 다듬거나 줄이지 마세요.
- 사건은 시간 순서대로 간결히 정리하되, 추측·창작 금지입니다. 없는 내용을 지어내지 마세요.
- 직전 청크와 겹치는 부분에서 이미 언급된 사건은 다시 쓰지 마세요. 아래 "이미 정리된 사건" 목록에 있는 내용과 같은 사건이면 events에서 빼고, 새로 등장한 사건만 events에 넣으세요. (표현만 조금 달라도 같은 사건이면 중복입니다. characters·child_quotes·settings·objects·emotions에는 이 규칙을 적용하지 마세요 — 아이의 말은 언제나 전부 보존합니다.)
- 인물 이름은 원문 표기 그대로 쓰세요. 임의 교정·치환 금지입니다.
- 각 목록은 해당 내용이 없으면 빈 배열이어도 됩니다.
- JSON만 출력하고 다른 텍스트는 없어야 합니다.

응답 JSON 스키마:
{
  "characters": [{"name": "", "traits": ""}],
  "settings": [""],
  "events": [""],
  "emotions": [""],
  "child_quotes": [""],
  "objects": [""]
}

직전 조각에서 이미 정리된 사건(events에 다시 넣지 말 것):
{{previous_events}}

분석할 텍스트 조각:
{{chunk}}
"""

# 문장 종결부(., !, ?, …) 뒤의 공백을 기준으로 분할한다.
# 한국어 종결 "다." / "요." 도 마침표로 끝나므로 이 패턴에 포함된다.
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


class TextCompressError(Exception):
    """긴 텍스트 압축 오류."""


def _split_paragraph_to_sentences(para: str) -> list[str]:
    """단락을 문장 단위로 분할합니다.

    마침표, 느낌표, 물음표, 줄임표 다음의 공백을 기준으로 분할합니다.
    종결부호가 전혀 없으면 줄바꿈을 소프트 경계로 사용합니다.
    """
    if not para.strip():
        return []
    parts = [p for p in _SENTENCE_END.split(para) if p.strip()]
    if len(parts) <= 1:
        parts = [ln.strip() for ln in para.split("\n") if ln.strip()]
    return [p.strip() for p in parts if p.strip()]


def split_into_chunks(text: str, *, max_chars: int = 2500, overlap: int = 150) -> list[str]:
    """긴 텍스트를 최대 max_chars 크기의 청크로 분할합니다.

    문단(빈 줄) 경계를 우선하고, 문단이 너무 길면 문장 경계로 자릅니다.
    문장 중간은 자르지 않으며, 연속 청크는 overlap 문자만큼 문맥을 공유합니다.
    """
    if not text or not text.strip():
        return []

    if len(text) <= max_chars:
        return [text]

    # 1) 문단(빈 줄) 경계로 먼저 분할
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text)]
    paragraphs = [p for p in paragraphs if p]

    if not paragraphs:
        return []

    def pack_items(items: list[str], sep: str, limit: int) -> list[str]:
        """items를 sep로 연결하면서 limit을 초과하지 않게 묶습니다."""
        chunks: list[str] = []
        current = ""
        for item in items:
            candidate = current + sep + item if current else item
            if len(candidate) <= limit:
                current = candidate
            else:
                if current:
                    chunks.append(current)
                current = item
        if current:
            chunks.append(current)
        return chunks

    # 2) 문단을 청크로 묶기
    para_chunks = pack_items(paragraphs, "\n\n", max_chars)

    # 3) 여전히 max_chars를 넘는 청크는 문장 경계로 재분할
    final_chunks: list[str] = []
    for para_chunk in para_chunks:
        if len(para_chunk) <= max_chars:
            final_chunks.append(para_chunk)
            continue
        sentences = _split_paragraph_to_sentences(para_chunk)
        sent_chunks = pack_items(sentences, " ", max_chars)
        for sent_chunk in sent_chunks:
            if len(sent_chunk) <= max_chars:
                final_chunks.append(sent_chunk)
            else:
                # 극단적 경우: 종결부호가 전혀 없는 단일 문장이 max_chars 초과.
                # 이때만 하드 슬라이스를 허용한다.
                for i in range(0, len(sent_chunk), max_chars):
                    final_chunks.append(sent_chunk[i:i + max_chars])

    # 4) overlap 부여(후처리): 직전 청크의 끝 overlap 문자를 앞에 덧붙인다
    if overlap > 0 and len(final_chunks) > 1:
        overlapped = [final_chunks[0]]
        for i in range(1, len(final_chunks)):
            prefix = final_chunks[i - 1][-overlap:] + "\n"
            overlapped.append(prefix + final_chunks[i])
        final_chunks = overlapped

    return [c for c in final_chunks if c]


def merge_summaries(summaries: list[dict]) -> dict:
    """청크별 요약들을 하나로 병합합니다(LLM 미사용).

    인물은 이름 기준 병합, 배경/사물/감정은 중복 제거(등장 순서 유지),
    사건은 순서대로 이어붙이되 인접 중복만 제거, 아이의 말은 전량 보존합니다.
    """
    result: dict = {
        "characters": [],
        "settings": [],
        "events": [],
        "emotions": [],
        "child_quotes": [],
        "objects": [],
    }

    # 방어적 처리: dict가 아닌 항목은 건너뛴다
    valid_summaries = [s for s in summaries if isinstance(s, dict)]

    # characters: 이름 기준 병합(등장 순서 유지)
    char_map: dict[str, list[str]] = {}
    for summary in valid_summaries:
        chars = summary.get("characters", [])
        if not isinstance(chars, list):
            continue
        for char in chars:
            if isinstance(char, dict):
                name = str(char.get("name", "")).strip()
                traits = str(char.get("traits", "")).strip()
            elif isinstance(char, str):
                name = char.strip()
                traits = ""
            else:
                continue
            if not name:
                continue
            if name not in char_map:
                char_map[name] = []
            if traits:
                char_map[name].append(traits)

    for name, trait_strings in char_map.items():
        # traits: "," 분할 후 중복 제거하며 순서 보존, 다시 이어붙임
        all_traits: list[str] = []
        for trait_str in trait_strings:
            for t in trait_str.split(","):
                t = t.strip()
                if t and t not in all_traits:
                    all_traits.append(t)
        result["characters"].append({"name": name, "traits": ", ".join(all_traits)})

    # settings / objects / emotions: 중복 제거하며 등장 순서 유지
    for key in ("settings", "objects", "emotions"):
        seen: set[str] = set()
        for summary in valid_summaries:
            items = summary.get(key, [])
            if not isinstance(items, list):
                continue
            for item in items:
                s = str(item).strip()
                if s and s not in seen:
                    result[key].append(s)
                    seen.add(s)

    # events: 청크 순서대로 이어붙이되 인접 중복만 제거(겹침 구간 때문에 생김)
    for summary in valid_summaries:
        events = summary.get("events", [])
        if not isinstance(events, list):
            continue
        for event in events:
            s = str(event).strip()
            if s and (not result["events"] or s != result["events"][-1]):
                result["events"].append(s)

    # child_quotes: 전부 보존(정확히 같은 중복만 제거)
    seen_quotes: set[str] = set()
    for summary in valid_summaries:
        quotes = summary.get("child_quotes", [])
        if not isinstance(quotes, list):
            continue
        for quote in quotes:
            s = str(quote).strip()
            if s and s not in seen_quotes:
                result["child_quotes"].append(s)
                seen_quotes.add(s)

    return result


def render_story_brief(merged: dict, *, max_chars: int = 2000) -> str:
    """병합된 요약 딕셔너리를 한국어 구조화 텍스트로 렌더링한다.

    merged에 일부 키가 없을 수 있으므로 항상 .get() 또는 []로 접근한다.
    키: characters (list of {"name": str, "traits": str}), settings, objects, events, emotions, child_quotes (lists of str).
    """

    def _render(w: dict) -> str:
        sections = []

        chars = w.get("characters", [])
        if chars:
            lines = ["[등장인물]"]
            for char in chars:
                name = char.get("name", "")
                if not name:
                    continue
                traits = char.get("traits", "")
                lines.append(f"\n- {name}: {traits}" if traits else f"\n- {name}")
            sections.append("".join(lines))

        settings = w.get("settings", [])
        if settings:
            lines = ["[배경]"]
            for item in settings:
                lines.append(f"\n- {item}")
            sections.append("".join(lines))

        objects = w.get("objects", [])
        if objects:
            lines = ["[사물]"]
            for item in objects:
                lines.append(f"\n- {item}")
            sections.append("".join(lines))

        events = w.get("events", [])
        if events:
            lines = ["[일어난 일]"]
            for i, item in enumerate(events, start=1):
                lines.append(f"\n{i}. {item}")
            sections.append("".join(lines))

        child_quotes = w.get("child_quotes", [])
        if child_quotes:
            lines = ["[아이가 한 말]"]
            for quote in child_quotes:
                lines.append(f'\n- "{quote}"')
            sections.append("".join(lines))

        emotions = w.get("emotions", [])
        if emotions:
            lines = ["[분위기]"]
            for item in emotions:
                lines.append(f"\n- {item}")
            sections.append("".join(lines))

        return "\n\n".join(sections)

    working = {
        "characters": list(merged.get("characters") or []),
        "settings": list(merged.get("settings") or []),
        "objects": list(merged.get("objects") or []),
        "events": list(merged.get("events") or []),
        "emotions": list(merged.get("emotions") or []),
        "child_quotes": list(merged.get("child_quotes") or []),
    }
    text = _render(working)
    if len(text) <= max_chars:
        return text

    # 축약 우선순위: events(중간부터) > settings > objects > emotions
    # child_quotes 와 characters 는 절대 줄이지 않는다

    # Step 1 — events를 가운데부터 제거, 처음과 끝은 유지
    while len(_render(working)) > max_chars and len(working["events"]) > 2:
        working["events"].pop(len(working["events"]) // 2)  # 가운데부터 제거
    # 만약 events가 2개만 남았으면 최종적으로 첫 번째만 유지
    if len(_render(working)) > max_chars and len(working["events"]) == 2:
        working["events"] = [working["events"][0]]

    # Step 2 — settings 제거
    while len(_render(working)) > max_chars and working["settings"]:
        working["settings"].pop()

    # Step 3 — objects 제거
    while len(_render(working)) > max_chars and working["objects"]:
        working["objects"].pop()

    # Step 4 — emotions 제거
    while len(_render(working)) > max_chars and working["emotions"]:
        working["emotions"].pop()

    text = _render(working)
    if len(text) > max_chars:
        text = text[:max_chars]  # 마커/말줄임표 붙이지 않는다
    return text


def _format_previous_events(events: list[str], limit: int = PREVIOUS_EVENTS_LIMIT) -> str:
    """직전 청크의 events를 프롬프트 변수 문자열로 만든다(첫 청크는 빈 목록)."""
    items = [str(e).strip() for e in (events or []) if str(e).strip()]
    if not items:
        return "(없음 — 첫 조각입니다)"
    return "\n".join(f"- {e}" for e in items[-limit:])


def ensure_prompt(db) -> PromptVersion:
    """청크 요약 프롬프트 보장(멱등)."""
    svc = PromptService(db)
    try:
        pv = svc.get_active(ENGINE_NAME, PROMPT_NAME)
        if pv.template == CHUNK_SUMMARY_PROMPT:
            return pv
    except PromptNotFoundError:
        pass
    new_pv = svc.register(
        ENGINE_NAME,
        PROMPT_NAME,
        CHUNK_SUMMARY_PROMPT,
        changelog="긴 텍스트 청크 구조화 요약 프롬프트 최초 등록",
    )
    return svc.activate(ENGINE_NAME, PROMPT_NAME, new_pv.version)


async def compress_story_text(
    db,
    router: LLMRouter,
    text: str,
    *,
    max_input_chars: int = 50000,
) -> dict:
    """긴 이야기 텍스트를 청크로 나누어 병렬 요약하고 통합합니다.

    3000자 이하 입력은 LLM 호출 없이 원문을 그대로 돌려줍니다(비용 0).
    청크 요약이 실패한 조각은 건너뛰고 나머지로 계속 진행합니다.
    """
    text = text or ""
    truncated_input = len(text) > max_input_chars
    if truncated_input:
        text = text[:max_input_chars]

    # 짧은 입력은 압축이 불필요하다 — LLM/DB 접근 없이 즉시 반환
    if len(text) <= 3000:
        return {
            "brief": text,
            "was_compressed": False,
            "chunks": 1 if text else 0,
            "child_quotes": [],
            "truncated_input": truncated_input,
            "cost_usd": 0.0,
            "skipped_chunks": 0,
        }

    ensure_prompt(db)
    chunks = split_into_chunks(text)
    if not chunks:
        return {
            "brief": "",
            "was_compressed": False,
            "chunks": 0,
            "child_quotes": [],
            "truncated_input": truncated_input,
            "cost_usd": 0.0,
            "skipped_chunks": 0,
        }

    # SQLAlchemy Session은 async-safe하지 않으므로 프롬프트 렌더링은 await 이전에 모두 끝낸다
    svc = PromptService(db)
    template = svc.get_active(ENGINE_NAME, PROMPT_NAME).template

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_CHUNKS)

    async def _summarize_one(rendered: str, chunk: str) -> tuple[dict | None, float]:
        cost = 0.0
        async with semaphore:
            for _attempt in range(2):  # 최초 1회 + 재시도 1회
                result = await router.complete(
                    system=rendered,
                    user=chunk,
                    temperature=0.2,
                    json_mode=True,
                )
                cost += result.cost_usd  # 실패한 호출의 비용도 합산
                try:
                    parsed = json.loads(result.text)
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(parsed, dict):
                    return parsed, cost
        return None, cost  # 파싱 2회 실패 -> 이 청크는 건너뜀

    summaries: list[dict] = []
    total_cost = 0.0
    skipped = 0

    sequential = len(chunks) <= SEQUENTIAL_MAX_CHUNKS
    if sequential:  # 품질 우선 — 직전 events를 넘겨 중복 사건을 억제한다
        prev_events: list[str] = []
        for chunk in chunks:
            rendered = PromptService.render(
                template,
                {"chunk": chunk, "previous_events": _format_previous_events(prev_events)},
            )
            try:
                summary, cost = await _summarize_one(rendered, chunk)
            except Exception:  # 한 조각이 죽어도 전체를 실패시키지 않는다
                skipped += 1
                continue
            total_cost += cost
            if summary is None:
                skipped += 1
                continue
            summaries.append(summary)
            events = summary.get("events")
            if isinstance(events, list) and events:
                prev_events = [str(e).strip() for e in events if str(e).strip()] or prev_events
    else:  # 청크가 많으면 속도 우선 — 병렬 3, previous_events는 생략
        rendered_prompts = [
            PromptService.render(
                template,
                {"chunk": c, "previous_events": _format_previous_events([])},
            )
            for c in chunks
        ]
        results = await asyncio.gather(
            *[_summarize_one(p, c) for p, c in zip(rendered_prompts, chunks)],
            return_exceptions=True,
        )

        for item in results:
            if isinstance(item, BaseException):
                # 예외가 나도 전체를 실패시키지 않는다
                skipped += 1
                continue
            summary, cost = item
            total_cost += cost
            if summary is None:
                skipped += 1
            else:
                summaries.append(summary)

    merged = merge_summaries(summaries)
    brief = render_story_brief(merged, max_chars=2000)

    return {
        "brief": brief,
        "was_compressed": True,
        "chunks": len(chunks),
        "child_quotes": merged["child_quotes"],
        "truncated_input": truncated_input,
        "cost_usd": float(total_cost),
        "skipped_chunks": skipped,
        "mode": "sequential" if sequential else "parallel",
    }
