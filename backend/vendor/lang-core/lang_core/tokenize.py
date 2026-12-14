from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .contracts import Turn


@dataclass
class Utterance:
    text: str
    start: int  # 원문 text 내 오프셋
    end: int
    speaker: str = "child"


_SPLIT = re.compile(r"[.!?。\n]+")
PUNCT = ".,!?~\"'()[]…·:;"
SENTENCE_ENDINGS = (
    "습니다",
    "ㅂ니다",
    "세요",
    "구나",
    "는데",
    "거든",
    "잖아",
    "다",
    "요",
    "죠",
    "네",
    "까",
    "지",
    "야",
    "어",
    "아",
    "군",
    "래",
    "데",
)


def utterances(text: str, turns: Optional[List[Turn]] = None) -> List[Utterance]:
    """turns 가 None 이면 _SPLIT 로 분할. 각 조각은 양끝 공백을 제거한 범위를 원문 오프셋으로 기록.
    빈 조각은 버린다. 구분자가 하나도 없으면 전체(strip 범위)가 발화 1개. text 가 공백뿐이면 [].
    turns 가 주어지면 speaker == "child" 인 턴만, 턴 하나 = 발화 하나. 오프셋은 text.find(turn.text, cursor)
    로 순차 탐색하고 cursor 를 그 끝으로 옮긴다. find 가 -1 이면 ValueError("turn text not found in sample text")."""
    result: List[Utterance] = []

    if turns is not None:
        cursor = 0
        for turn in turns:
            if turn.speaker != "child":
                continue
            idx = text.find(turn.text, cursor)
            if idx == -1:
                raise ValueError("turn text not found in sample text")
            start = idx
            end = idx + len(turn.text)
            result.append(Utterance(text=text[start:end], start=start, end=end, speaker=turn.speaker))
            cursor = end
        return result

    if text.strip() == "":
        return []

    pieces = _SPLIT.split(text)
    cursor = 0
    for piece in pieces:
        if piece == "":
            continue
        idx = text.find(piece, cursor)
        if idx == -1:
            continue
        raw_end = idx + len(piece)
        start = idx
        end = raw_end
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        cursor = raw_end
        if start >= end:
            continue
        result.append(Utterance(text=text[start:end], start=start, end=end))
    return result


def eojeol(utt: Utterance) -> List[Tuple[str, int, int]]:
    """utt.text 를 공백으로 분리. 각 토큰의 양끝에서 PUNCT 문자를 벗겨내고 (token, start, end) 를
    원문 오프셋(utt.start 기준 환산)으로 반환. 벗겨낸 뒤 빈 토큰은 제거."""
    result: List[Tuple[str, int, int]] = []
    for match in re.finditer(r"\S+", utt.text):
        raw = match.group(0)
        rel_start = match.start()
        rel_end = match.end()

        local_start = 0
        local_end = len(raw)
        while local_start < local_end and raw[local_start] in PUNCT:
            local_start += 1
        while local_end > local_start and raw[local_end - 1] in PUNCT:
            local_end -= 1

        token = raw[local_start:local_end]
        if token == "":
            continue

        start = utt.start + rel_start + local_start
        end = utt.start + rel_start + local_end
        result.append((token, start, end))
    return result


def is_complete(utt: Utterance) -> bool:
    """eojeol(utt) 의 마지막 토큰이 SENTENCE_ENDINGS 중 하나로 끝나면 True. 토큰이 없으면 False."""
    tokens = eojeol(utt)
    if not tokens:
        return False
    last_token = tokens[-1][0]
    for ending in SENTENCE_ENDINGS:
        if last_token.endswith(ending):
            return True
    return False
