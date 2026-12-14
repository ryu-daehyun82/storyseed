from __future__ import annotations

from typing import List, Tuple

from ..contracts import FeatureEvent
from ..tokenize import Utterance, eojeol, is_complete

EXTRACTOR = "rule:sentence/0.1"


def extract(sample, utts: List[Utterance]) -> Tuple[dict, List[FeatureEvent]]:
    # 각 발화의 어절 수를 센다.
    eojeol_counts = [len(eojeol(u)) for u in utts]
    total_eojeol = sum(eojeol_counts)
    n_utterances = len(utts)

    if n_utterances == 0:
        mlu_w = 0.0
    else:
        mlu_w = round(total_eojeol / n_utterances, 3)

    if n_utterances == 0:
        max_len = 0
        min_len = 0
    else:
        max_len = max(eojeol_counts)
        min_len = min(eojeol_counts)

    if n_utterances == 0:
        completeness_rate = 0.0
    else:
        complete_n = 0
        for u in utts:
            if is_complete(u):
                complete_n += 1
        completeness_rate = round(complete_n / n_utterances, 3)

    metrics = {
        "n_utterances": n_utterances,
        "total_eojeol": total_eojeol,
        "mlu_w": mlu_w,
        "max_utterance_len": max_len,
        "min_utterance_len": min_len,
        "completeness_rate": completeness_rate,
    }

    events: List[FeatureEvent] = []

    # 발화가 둘 이상일 때만 불완결 발화를 신호로 잡는다.
    if n_utterances >= 2:
        for u in utts:
            if not is_complete(u):
                events.append(
                    FeatureEvent(
                        type="SENTENCE_FRAGMENT",
                        severity=0.5,
                        evidence_text=u.text,
                        pos_start=u.start,
                        pos_end=u.end,
                        confidence=0.6,
                        extractor=EXTRACTOR,
                    )
                )

    # 어절이 충분히 많은데 평균이 낮으면 확장 부족 신호.
    if total_eojeol >= 5 and mlu_w < 3.0:
        severity = round(min(1.0, (3.0 - mlu_w) / 3.0), 3)
        # 어절 수가 가장 적은 발화를 찾는다. 동률이면 먼저 나온 것을 쓴다.
        min_index = 0
        min_count = eojeol_counts[0] if eojeol_counts else 0
        for i in range(1, n_utterances):
            if eojeol_counts[i] < min_count:
                min_count = eojeol_counts[i]
                min_index = i
        target = utts[min_index]
        events.append(
            FeatureEvent(
                type="SENTENCE_EXPANSION_LOW",
                severity=severity,
                evidence_text=target.text,
                pos_start=target.start,
                pos_end=target.end,
                confidence=0.8,
                extractor=EXTRACTOR,
                value=mlu_w,
            )
        )

    return metrics, events
