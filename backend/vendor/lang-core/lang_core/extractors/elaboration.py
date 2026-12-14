from __future__ import annotations

from typing import List, Optional, Tuple

from .. import observe
from . import connective

EXTRACTOR = "llm:observe/0.1"


def level_from(obs: Optional[dict]) -> Optional[int]:
    """obs None → None. ELABORATION_KEYS 순서로 answer True 가 연속되는 개수(첫 non-True 에서 멈춤) → 0..4."""
    if obs is None:
        return None
    level = 0
    for key in observe.ELABORATION_KEYS:
        item = obs.get(key)
        answer = item.get("answer") if isinstance(item, dict) else None
        if answer is True:
            level += 1
        elif answer is None:
            # 멈춘 항목이 None(판단불가)이면 수준을 확정할 수 없으므로 None
            return None
        else:
            break
    return level


def extract(sample, utts, obs: Optional[dict], total_eojeol: int) -> Tuple[dict, List]:
    """metrics: elaboration_level (int|None), elaboration_observations ({key: answer} 또는 None), causal_valid (obs 의 cause_is_valid answer 또는 None), causal_token_count (utts 의 어절 중 CAUSAL 원소를 부분문자열로 포함하는 토큰 수).
    events (obs 가 있을 때만, gate="REVIEW", confidence 0.7):
      - ELABORATION_LOW: total_eojeol >= 5 and level <= 1 → severity = round((2 - level) / 2, 3) (level 0→1.0, 1→0.5), value=level, evidence = 첫 발화 텍스트(utts[0].text, pos=utts[0].start/end). utts 비면 생략.
      - CAUSE_EXPRESSION_WEAK: causal_token_count >= 1 and causal_valid is False → severity 0.6, evidence = CAUSAL 원소를 포함하는 첫 어절 토큰(pos 는 그 토큰 오프셋). obs 의 cause_is_valid 가 grounded 면 그 evidence/pos 를 우선 사용."""
    from ..contracts import FeatureEvent
    from ..tokenize import eojeol

    level = level_from(obs)

    if obs is None:
        observations_answers = None
        causal_valid = None
    else:
        observations_answers = {}
        for key in observe.ELABORATION_KEYS:
            item = obs.get(key)
            observations_answers[key] = item.get("answer") if isinstance(item, dict) else None
        causal_item = obs.get("cause_is_valid")
        causal_valid = causal_item.get("answer") if isinstance(causal_item, dict) else None

    # CAUSAL 원소를 부분문자열로 포함하는 어절 토큰 수
    causal_token_count = 0
    for utt in (utts or []):
        for tok, s, e in eojeol(utt):
            for marker in connective.CAUSAL:
                if marker and marker in tok:
                    causal_token_count += 1
                    break

    metrics = {
        "elaboration_level": level,
        "elaboration_observations": observations_answers,
        "causal_valid": causal_valid,
        "causal_token_count": causal_token_count,
    }

    events: List = []
    if obs is None:
        return metrics, events

    if total_eojeol >= 5 and level is not None and level <= 1:
        if utts:
            first = utts[0]
            severity = round((2 - level) / 2.0, 3)
            events.append(FeatureEvent(
                type="ELABORATION_LOW",
                severity=severity,
                evidence_text=first.text,
                pos_start=first.start,
                pos_end=first.end,
                confidence=0.7,
                extractor=EXTRACTOR,
                gate="REVIEW",
                value=level,
            ))

    if causal_token_count >= 1 and causal_valid is False:
        evidence_text = None
        pos_start = 0
        pos_end = 0
        causal_item = obs.get("cause_is_valid")
        if isinstance(causal_item, dict) and causal_item.get("grounded") is True:
            evidence_text = causal_item.get("evidence") or ""
            pos_start = causal_item.get("pos_start", 0)
            pos_end = causal_item.get("pos_end", 0)
        if not evidence_text:
            found = False
            for utt in (utts or []):
                for tok, s, e in eojeol(utt):
                    hit = False
                    for marker in connective.CAUSAL:
                        if marker and marker in tok:
                            hit = True
                            break
                    if hit:
                        evidence_text = tok
                        pos_start = s
                        pos_end = e
                        found = True
                        break
                if found:
                    break
        if evidence_text:
            events.append(FeatureEvent(
                type="CAUSE_EXPRESSION_WEAK",
                severity=0.6,
                evidence_text=evidence_text,
                pos_start=pos_start,
                pos_end=pos_end,
                confidence=0.7,
                extractor=EXTRACTOR,
                gate="REVIEW",
            ))

    return metrics, events
