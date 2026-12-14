from __future__ import annotations

from typing import List, Tuple

from ..contracts import FeatureEvent
from ..tokenize import Utterance, eojeol

EXTRACTOR = "rule:connective/0.1"

CONNECTIVES = (
    "그래서",
    "그리고",
    "그런데",
    "근데",
    "하지만",
    "그러나",
    "왜냐하면",
    "따라서",
    "그러면",
    "그러니까",
    "그래가지고",
    "또",
    "또한",
    "그다음에",
)

CAUSAL = ("왜냐하면", "그래서", "따라서", "때문에", "해서")
EXACT_ONLY = ("또",)  # 접두 매칭하면 또래·또는 까지 잡힌다


def _match_connective(token: str):
    # 주어진 순서대로 검사하여 첫 번째로 일치하는 표준형을 돌려준다.
    for c in CONNECTIVES:
        if c in EXACT_ONLY:
            matched = (token == c)
        else:
            matched = (token == c or token.startswith(c))
        if matched:
            return c
    return None


def extract(sample, utts: List[Utterance]) -> Tuple[dict, List[FeatureEvent]]:
    connective_count = 0
    causal_count = 0
    connective_counts: dict = {}
    # 표준형별 첫 등장 정보를 기록한다.
    first_raw: dict = {}
    first_span: dict = {}

    for u in utts:
        for tok, s, e in eojeol(u):
            matched = _match_connective(tok)
            if matched is not None:
                connective_count += 1
                if matched not in connective_counts:
                    connective_counts[matched] = 0
                    first_raw[matched] = tok
                    first_span[matched] = (s, e)
                connective_counts[matched] += 1
            for c in CAUSAL:
                if c in tok:
                    causal_count += 1
                    break

    # 대표 접속부사와 그 비중
    dominant = None
    dominant_count = 0
    for c in connective_counts:
        if connective_counts[c] > dominant_count:
            dominant_count = connective_counts[c]
            dominant = c

    if connective_count == 0:
        dominant_share = 0.0
    else:
        dominant_share = round(dominant_count / connective_count, 3)

    metrics = {
        "connective_count": connective_count,
        "connective_types": len(connective_counts),
        "causal_count": causal_count,
        "connective_counts": connective_counts,
        "dominant_connective_share": dominant_share,
    }

    events: List[FeatureEvent] = []

    if dominant is not None and dominant_count >= 3 and dominant_share >= 0.5:
        pos_start, pos_end = first_span[dominant]
        events.append(
            FeatureEvent(
                type="CONNECTIVE_REPETITION",
                severity=round(min(1.0, dominant_count / 6.0), 3),
                evidence_text=first_raw[dominant],
                pos_start=pos_start,
                pos_end=pos_end,
                confidence=0.95,
                extractor=EXTRACTOR,
                token=dominant,
                count=dominant_count,
            )
        )

    return metrics, events
