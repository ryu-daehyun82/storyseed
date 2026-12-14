from __future__ import annotations
import math

from typing import List, Optional, Tuple

from ..contracts import FeatureEvent

EXTRACTOR = "rule:comprehension/0.1"

PUNCT = ".,!?~\"'()[]…·:;"


def _strip_punct(token: str) -> str:
    start = 0
    end = len(token)
    while start < end and token[start] in PUNCT:
        start += 1
    while end > start and token[end - 1] in PUNCT:
        end -= 1
    return token[start:end]


def _keys_of(element: str) -> List[str]:
    """요소 문자열을 공백으로 나눈 어절(양끝 PUNCT 제거) 중 2글자 이상인 것의 앞 2글자 목록.
    그런 어절이 없으면 요소 전체(공백 제거)를 하나의 키로.
    한계: 동사 활용형은 앞 2글자가 달라져 못 잡는다('이김' vs '이겼어'). 기대 요소는 명사 위주로 적을 것."""
    if not element:
        return []
    keys: List[str] = []
    for raw in element.split():
        token = _strip_punct(raw)
        if len(token) >= 2:
            keys.append(token[:2])
    if keys:
        return keys
    compact = "".join(element.split())
    if compact:
        return [compact]
    return []


def element_recalled(element: str, text: str) -> bool:
    """요소 키의 2/3 이상(올림)이 text 에 부분문자열로 있어야 회상. 동의어는 어휘 매칭으로 못 잡는다(치료사 정정 대상). text 비거나 키 없으면 False."""
    if not text:
        return False
    keys = [k for k in _keys_of(element) if k]
    if not keys:
        return False
    required = math.ceil(len(keys) * 2 / 3)
    present = sum(1 for key in keys if key in text)
    return present >= required


def _coerce_int(v) -> Optional[int]:
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def extract(sample, utts) -> Tuple[dict, List[FeatureEvent]]:
    context = sample.context if isinstance(getattr(sample, "context", None), dict) else {}

    expected_elements: List[str] = []
    raw_elements = context.get("expected_elements")
    if isinstance(raw_elements, list):
        for item in raw_elements:
            if isinstance(item, str) and item.strip():
                expected_elements.append(item)

    text = sample.text if isinstance(getattr(sample, "text", None), str) else ""

    metrics: dict = {}
    expected_n = len(expected_elements)
    metrics["expected_n"] = expected_n

    if expected_n > 0:
        recalled_elements: List[str] = []
        missed_elements: List[str] = []
        for element in expected_elements:
            if element_recalled(element, text):
                recalled_elements.append(element)
            else:
                missed_elements.append(element)
        recalled_n = len(recalled_elements)
        recall_rate = round(recalled_n / expected_n, 3)
        metrics["recalled_n"] = recalled_n
        metrics["recall_rate"] = recall_rate
        metrics["missed_elements"] = missed_elements
        metrics["recalled_elements"] = recalled_elements

    steps: Optional[int] = None
    done: Optional[int] = None
    instruction = context.get("instruction")
    if isinstance(instruction, dict):
        raw_steps = _coerce_int(instruction.get("steps"))
        raw_done = _coerce_int(instruction.get("done"))
        if raw_steps is not None and raw_done is not None and raw_steps > 0:
            steps = raw_steps
            done = raw_done

    if steps is not None and done is not None:
        instruction_rate: Optional[float] = round(done / steps, 3)
    else:
        instruction_rate = None

    metrics["instruction_steps"] = steps
    metrics["instruction_done"] = done
    metrics["instruction_rate"] = instruction_rate

    events: List[FeatureEvent] = []

    if (
        expected_n >= 2
        and metrics.get("recall_rate") is not None
        and metrics["recall_rate"] < 0.5
        and text != ""
    ):
        recall_rate = metrics["recall_rate"]
        missed_elements = metrics.get("missed_elements", [])
        severity = round(1 - recall_rate, 3)
        if utts:
            first = utts[0]
            evidence_text = first.text
            pos_start = first.start
            pos_end = first.end
        else:
            snippet = text[:40]
            evidence_text = snippet
            pos_start = 0
            pos_end = len(snippet)
        events.append(
            FeatureEvent(
                type="RETELL_ELEMENTS_MISSED",
                severity=severity,
                evidence_text=evidence_text,
                pos_start=pos_start,
                pos_end=pos_end,
                confidence=0.9,
                extractor=EXTRACTOR,
                gate="COMMIT",
                value=recall_rate,
                count=len(missed_elements),
            )
        )

    if (
        instruction_rate is not None
        and steps is not None
        and done is not None
        and instruction_rate < 0.5
        and steps >= 2
    ):
        events.append(
            FeatureEvent(
                type="INSTRUCTION_STEPS_MISSED",
                severity=round(1 - instruction_rate, 3),
                evidence_text=f"[instruction {done}/{steps}]",
                pos_start=0,
                pos_end=0,
                confidence=0.9,
                extractor=EXTRACTOR,
                gate="COMMIT",
                value=instruction_rate,
                count=steps - done,
            )
        )

    return metrics, events
