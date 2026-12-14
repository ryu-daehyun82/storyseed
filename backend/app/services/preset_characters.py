"""기본 캐릭터가 없을 때 사용할 프리셋 캐릭터 카탈로그."""

from __future__ import annotations

import copy
from typing import Any

PRESET_CHARACTERS: list[dict[str, Any]] = [
    {
        "key": "puppy",
        "name": "멍멍이",
        "kind": "animal",
        "emoji": "🐶",
        "immutable": {
            "species": "강아지",
            "color": "파스텔 크림색",
            "visual": "둥근 눈과 웃는 표정을 가진 파스텔 크림색 강아지",
            "personification": True,
        },
        "mutable": {
            "personality": "씩씩함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "3-5",
    },
    {
        "key": "kitten",
        "name": "야옹이",
        "kind": "animal",
        "emoji": "🐱",
        "immutable": {
            "species": "고양이",
            "color": "파스텔 하늘색",
            "visual": "둥근 눈과 부드러운 미소를 가진 파스텔 하늘색 고양이",
            "personification": True,
        },
        "mutable": {
            "personality": "다정함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "3-5",
    },
    {
        "key": "rabbit",
        "name": "깡총이",
        "kind": "animal",
        "emoji": "🐰",
        "immutable": {
            "species": "토끼",
            "color": "파스텔 분홍색",
            "visual": "둥근 눈과 환한 미소를 가진 파스텔 분홍색 토끼",
            "personification": True,
        },
        "mutable": {
            "personality": "장난꾸러기",
            "likes": "",
            "friend": "",
        },
        "age_hint": "3-5",
    },
    {
        "key": "dinosaur",
        "name": "쿵쿵이",
        "kind": "animal",
        "emoji": "🦕",
        "immutable": {
            "species": "공룡",
            "color": "파스텔 연두색",
            "visual": "둥근 눈과 씩씩한 미소를 가진 파스텔 연두색 공룡",
            "personification": True,
        },
        "mutable": {
            "personality": "용감함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "6-7",
    },
    {
        "key": "bear",
        "name": "포근이",
        "kind": "animal",
        "emoji": "🧸",
        "immutable": {
            "species": "곰",
            "color": "파스텔 보라색",
            "visual": "둥근 눈과 포근한 미소를 가진 파스텔 보라색 곰",
            "personification": True,
        },
        "mutable": {
            "personality": "포근함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "3-5",
    },
    {
        "key": "robot",
        "name": "삐삐",
        "kind": "object",
        "emoji": "🤖",
        "immutable": {
            "species": "로봇",
            "color": "파스텔 회색",
            "visual": "둥근 눈과 반가운 미소를 가진 파스텔 회색 로봇",
            "personification": True,
        },
        "mutable": {
            "personality": "똑똑함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "8-9",
    },
    {
        "key": "star",
        "name": "반짝이",
        "kind": "nature",
        "emoji": "⭐",
        "immutable": {
            "species": "별",
            "color": "파스텔 노란색",
            "visual": "둥근 눈과 빛나는 미소를 가진 파스텔 노란색 별",
            "personification": True,
        },
        "mutable": {
            "personality": "반짝임",
            "likes": "",
            "friend": "",
        },
        "age_hint": "all",
    },
    {
        "key": "cloud",
        "name": "몽실이",
        "kind": "nature",
        "emoji": "☁️",
        "immutable": {
            "species": "구름",
            "color": "파스텔 하늘색",
            "visual": "둥근 눈과 몽글몽글한 미소를 가진 파스텔 하늘색 구름",
            "personification": True,
        },
        "mutable": {
            "personality": "몽실몽실",
            "likes": "",
            "friend": "",
        },
        "age_hint": "3-5",
    },
    {
        "key": "airplane",
        "name": "붕붕이",
        "kind": "vehicle",
        "emoji": "✈️",
        "immutable": {
            "species": "비행기",
            "color": "파스텔 연두색",
            "visual": "둥근 눈과 신나는 미소를 가진 파스텔 연두색 비행기",
            "personification": True,
        },
        "mutable": {
            "personality": "씩씩함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "6-7",
    },
    {
        "key": "tree",
        "name": "푸르미",
        "kind": "nature",
        "emoji": "🌳",
        "immutable": {
            "species": "나무",
            "color": "파스텔 초록색",
            "visual": "둥근 눈과 푸근한 미소를 가진 파스텔 초록색 나무",
            "personification": True,
        },
        "mutable": {
            "personality": "평화로움",
            "likes": "",
            "friend": "",
        },
        "age_hint": "all",
    },
    {
        "key": "sun",
        "name": "햇살이",
        "kind": "nature",
        "emoji": "☀️",
        "immutable": {
            "species": "해",
            "color": "파스텔 노란색",
            "visual": "둥근 눈과 따뜻한 미소를 가진 파스텔 노란색 해",
            "personification": True,
        },
        "mutable": {
            "personality": "따뜻함",
            "likes": "",
            "friend": "",
        },
        "age_hint": "3-5",
    },
    {
        "key": "car",
        "name": "부릉이",
        "kind": "vehicle",
        "emoji": "🚗",
        "immutable": {
            "species": "자동차",
            "color": "파스텔 분홍색",
            "visual": "둥근 눈과 즐거운 미소를 가진 파스텔 분홍색 자동차",
            "personification": True,
        },
        "mutable": {
            "personality": "활기참",
            "likes": "",
            "friend": "",
        },
        "age_hint": "6-7",
    },
]


def _parse_age_hint(hint: str) -> tuple[int, int] | None:
    """나이 힌트 문자열을 (최소, 최대) 튜플로 변환합니다."""
    if not isinstance(hint, str):
        return None
    parts = hint.split("-")
    if len(parts) != 2:
        return None
    try:
        lo = int(parts[0])
        hi = int(parts[1])
    except ValueError:
        return None
    return lo, hi


def get_presets(age: int | None = None) -> list[dict[str, Any]]:
    """연령대에 맞는 프리셋 목록을 반환합니다. age가 None이면 전체를 반환합니다."""
    if age is None or not isinstance(age, int) or isinstance(age, bool) or age < 0:
        return copy.deepcopy(PRESET_CHARACTERS)

    filtered: list[dict[str, Any]] = []
    for char in PRESET_CHARACTERS:
        hint = char["age_hint"]
        if hint == "all":
            filtered.append(char)
            continue
        parsed = _parse_age_hint(hint)
        if parsed is None:
            continue
        lo, hi = parsed
        if lo <= age <= hi:
            filtered.append(char)

    if not filtered:
        return copy.deepcopy(PRESET_CHARACTERS)
    return copy.deepcopy(filtered)


def get_preset(key: str) -> dict[str, Any] | None:
    """key로 프리셋 하나를 찾습니다. 없으면 None."""
    if not isinstance(key, str) or not key.strip():
        return None
    normalized_key = key.strip().lower()
    for char in PRESET_CHARACTERS:
        if char["key"] == normalized_key:
            return copy.deepcopy(char)
    return None
