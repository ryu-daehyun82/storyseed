from __future__ import annotations

from typing import List, Tuple

from ..contracts import FeatureEvent
from ..tokenize import Utterance, eojeol

EXTRACTOR = "rule:vocab/0.1"

MATTR_WINDOW = 10


def extract(sample, utts: List[Utterance]) -> Tuple[dict, List[FeatureEvent]]:
    # 모든 발화의 어절을 순서대로 이어 붙인다.
    tokens: List[str] = []
    offsets: List[Tuple[int, int]] = []
    for u in utts:
        for tok, s, e in eojeol(u):
            tokens.append(tok)
            offsets.append((s, e))

    total_words = len(tokens)

    # 토큰별 등장 횟수와 첫 등장 위치를 기록한다.
    counts: dict = {}
    first_index: dict = {}
    for i, tok in enumerate(tokens):
        if tok not in counts:
            counts[tok] = 0
            first_index[tok] = i
        counts[tok] += 1

    ndw = len(counts)

    if total_words == 0:
        ttr = 0.0
    else:
        ttr = round(ndw / total_words, 3)

    # 이동 평균 TTR (창 10)
    if total_words == 0:
        mattr = 0.0
    elif total_words < MATTR_WINDOW:
        mattr = ttr
    else:
        shares = []
        for start in range(0, total_words - MATTR_WINDOW + 1):
            window = tokens[start:start + MATTR_WINDOW]
            distinct = len(set(window))
            shares.append(distinct / MATTR_WINDOW)
        mattr = round(sum(shares) / len(shares), 3)

    # 3회 이상 등장한 토큰들의 총 등장 수 비율
    if total_words == 0:
        repeated_word_ratio = 0.0
    else:
        repeated_total = 0
        for tok, c in counts.items():
            if c >= 3:
                repeated_total += c
        repeated_word_ratio = round(repeated_total / total_words, 3)

    # 가장 많이 등장한 토큰 (동률이면 먼저 나온 것)
    top_token = None
    top_count = 0
    for tok in counts:
        c = counts[tok]
        if c > top_count:
            top_count = c
            top_token = tok

    if total_words == 0:
        top_repeated = None
    else:
        top_repeated = [top_token, top_count]

    metrics = {
        "total_words": total_words,
        "ndw": ndw,
        "ttr": ttr,
        "mattr": mattr,
        "repeated_word_ratio": repeated_word_ratio,
        "top_repeated": top_repeated,
    }

    events: List[FeatureEvent] = []

    if top_token is not None and top_count >= 3 and repeated_word_ratio >= 0.15:
        idx = first_index[top_token]
        pos_start, pos_end = offsets[idx]
        events.append(
            FeatureEvent(
                type="WORD_REPETITION",
                severity=round(min(1.0, top_count / 6.0), 3),
                evidence_text=top_token,
                pos_start=pos_start,
                pos_end=pos_end,
                confidence=0.9,
                extractor=EXTRACTOR,
                token=top_token,
                count=top_count,
            )
        )

    return metrics, events
