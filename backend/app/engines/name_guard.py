"""이름 가드 모듈.

자동 파이프라인(그림 분석·발화 이해·주인공 선정)이 만들어 낸 캐릭터 이름이
보통명사/부사/대명사/서술구 등 **고유명사로 부적합**한지 판정한다.

설계 원칙
  - 표준 라이브러리만 사용하고 다른 app 모듈을 import 하지 않는다(순환 참조 방지).
  - 판정은 **완전 일치(exact match)** 로만 한다. 부분 문자열 매칭은 금지 —
    "친구"는 거부하지만 "동물친구"/"토끼친구"는 통과해야 한다.
  - 목록에 없는 새 이름(토토·핑핑·삐용 등)은 반드시 통과시킨다(거짓 양성 금지).
  - 절대 예외를 던지지 않는다. 오류 시에는 통과(False)시킨다.
"""

from __future__ import annotations

import re

__all__ = [
    "GENERIC_NAME_BLOCKLIST",
    "PARTICLE_ONLY",
    "normalize_name",
    "is_generic_name",
    "sanitize_character_name",
]

# 고유명사로 볼 수 없는 보통명사·부사·대명사·수사
GENERIC_NAME_BLOCKLIST: frozenset[str] = frozenset({
    "함께", "친구", "친구들", "인형", "아이", "아이들", "사람", "사람들",
    "동물", "우리", "모두", "다같이", "같이", "그것", "이것", "저것",
    "엄마", "아빠", "가족", "선생님", "무엇", "누구", "여기", "거기",
    "저기", "이름", "자기", "서로", "혼자", "정말", "진짜", "너무",
    "아주", "매우", "다시", "그냥", "얼른", "빨리", "이제", "오늘",
    "내일", "어제", "하나", "둘", "여러분",
    # 친족·관계어 — 발화에서 "토끼 친부랑" 처럼 라벨 다음 토큰이 이름으로
    # 채택되던 경로를 막는다. 아이 그림책에 등장인물 이름으로 나오면 안 된다.
    "친부", "친모", "생부", "생모", "부모", "조부", "조모",
    "어머니", "아버지", "할머니", "할아버지", "외할머니", "외할아버지",
    "형", "누나", "오빠", "언니", "동생", "형제", "자매", "남매", "쌍둥이",
    "삼촌", "외삼촌", "이모", "고모", "이모부", "고모부", "큰아빠", "작은아빠",
    "사촌", "친척", "조카", "손자", "손녀",
    "아기", "어른", "어린이", "아저씨", "아줌마", "아주머니", "짝꿍", "이웃",
    "형들", "누나들", "오빠들", "언니들", "동생들", "어른들", "친척들",
})

# 조사/어미 단독 토큰 (이름으로 부적합)
PARTICLE_ONLY: frozenset[str] = frozenset({
    "은", "는", "이", "가", "을", "를", "와", "과", "도", "에",
    "에서", "하고", "랑", "이랑", "의", "로", "으로", "께", "한테",
    "에게", "부터", "까지", "만", "요", "야", "아",
})

_HANGUL_RE = re.compile(r"[가-힣]")
_ALNUM_RE = re.compile(r"[가-힣a-zA-Z0-9]")
_LATIN_RE = re.compile(r"[a-z0-9]+")

# 서술구(문장)를 이름으로 오인하는 것만 막기 위한 느슨한 상한
# — 아동이 지은 긴 이름("무지개공주님" 등)을 잘라내지 않도록 여유를 둔다
_MAX_HANGUL_LEN = 8
_MAX_LATIN_LEN = 12


def normalize_name(name) -> str:
    """공백을 모두 제거하고 casefold 한 비교용 키를 만든다(None/비문자열 안전)."""
    try:
        if name is None:
            return ""
        return re.sub(r"\s+", "", str(name)).casefold()
    except Exception:  # pragma: no cover - 방어적 처리
        return ""


def is_generic_name(name, species=None) -> bool:
    """이름이 고유명사로 부적합하면 True(=거부)를 반환한다.

    거부 조건:
      1. 비어 있거나 공백뿐
      2. 보통명사 거부 목록에 완전 일치
      3. 조사/어미 단독 토큰
      4. species 와 완전히 동일 (예: name="토끼", species="토끼")
      5. 한글/영문/숫자를 하나도 포함하지 않음
      6. 너무 김 (한글 6자 초과 / 영문·숫자 12자 초과)
    """
    try:
        normalized = normalize_name(name)
        if not normalized:
            return True

        if normalized in GENERIC_NAME_BLOCKLIST:
            return True

        if normalized in PARTICLE_ONLY:
            return True

        if species is not None:
            norm_species = normalize_name(species)
            if norm_species and normalized == norm_species:
                return True

        if not _ALNUM_RE.search(normalized):
            return True

        hangul_count = len(_HANGUL_RE.findall(normalized))
        if hangul_count:
            if hangul_count > _MAX_HANGUL_LEN:
                return True
        elif _LATIN_RE.fullmatch(normalized):
            if len(normalized) > _MAX_LATIN_LEN:
                return True
        elif len(normalized) > _MAX_HANGUL_LEN:
            return True

        return False
    except Exception:  # pragma: no cover - 방어적 처리
        # 판정 실패 시에는 막지 않는다(아이가 지은 진짜 이름을 잃지 않기 위해).
        return False


def sanitize_character_name(name, species=None, fallback=None):
    """캐릭터 이름을 정화한다.

    Returns:
        - name 이 고유명사로 적합하면 strip 한 name
        - 부적합하면 fallback(작명 로직이 만든 애칭)이 적합할 때 그 값
        - 둘 다 부적합하면 None (호출자는 '이름 없는 일반 등장인물'로 처리)
    """
    try:
        if name is not None and not is_generic_name(name, species):
            return str(name).strip()

        if fallback is not None and not is_generic_name(fallback, species):
            return str(fallback).strip()

        return None
    except Exception:  # pragma: no cover - 방어적 처리
        return None
