"""주인공 자동 선정 엔진: 원화·발화·Story Bible에서 이야기의 주인공을 규칙 기반으로 고릅니다."""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional, TYPE_CHECKING

from app.engines.name_guard import is_generic_name, sanitize_character_name
from app.engines.prompts import PromptNotFoundError, PromptService
from app.services.preset_characters import get_presets

if TYPE_CHECKING:  # pragma: no cover - 타입 힌트 전용
    from app.engines.image_understanding import ArtworkAnalysis
    from app.engines.speech_understanding import SpeechIntent

# 카테고리 우선순위 (낮을수록 우선)
CATEGORY_PRIORITY: dict[str, int] = {
    "person": 1,
    "animal": 2,
    "vehicle": 3,
    "nature": 4,
    "object": 5,
}

# 카테고리별 키워드 (한국어·영어 혼용)
CATEGORY_RULES: dict[str, list[str]] = {
    "person": [
        "사람", "아이", "소년", "소녀", "남자", "여자", "아기", "어린이", "엄마", "아빠",
        "person", "child", "boy", "girl", "human", "kid", "baby", "man", "woman",
    ],
    "animal": [
        "강아지", "개", "고양이", "토끼", "곰", "공룡", "새", "물고기", "나비", "사자",
        "호랑이", "오리", "코끼리",
        "dog", "cat", "rabbit", "bunny", "bear", "dinosaur", "bird", "fish",
        "butterfly", "lion", "tiger", "duck", "elephant",
        # 아동 그림책에 흔한 동물 추가 — 사전이 좁으면 종족을 못 찾아 이름이 종족 자리에 들어간다
        "개구리", "문어", "여우", "부엉이", "올빼미", "다람쥐", "거북이", "펭귄",
        "돌고래", "고래", "상어", "병아리", "닭", "사슴", "늑대", "원숭이",
        "판다", "기린", "얼룩말", "하마", "악어", "뱀", "달팽이", "개미",
        "벌", "무당벌레", "잠자리", "햄스터", "양", "돼지", "소", "말",
        "쥐", "고슴도치", "너구리", "두더지", "박쥐",
        "frog", "octopus", "fox", "owl", "squirrel", "turtle", "tortoise",
        "penguin", "dolphin", "whale", "shark", "chick", "chicken", "deer",
        "wolf", "monkey", "panda", "giraffe", "zebra", "hippo", "crocodile",
        "snake", "snail", "ant", "bee", "ladybug", "dragonfly", "hamster",
        "sheep", "pig", "cow", "horse", "mouse", "hedgehog", "raccoon", "mole", "bat",
    ],
    "vehicle": [
        "자동차", "차", "비행기", "기차", "배", "로켓", "버스", "자전거", "트럭",
        "car", "airplane", "plane", "train", "ship", "boat", "rocket", "bus",
        "bike", "bicycle", "truck",
    ],
    "nature": [
        "해", "태양", "달", "별", "나무", "꽃", "구름", "산", "무지개", "바다", "강", "숲",
        "sun", "moon", "star", "tree", "flower", "cloud", "mountain", "rainbow",
        "sea", "river", "forest",
    ],
    "object": [
        "집", "공", "풍선", "우산", "로봇", "모자", "책",
        "house", "ball", "balloon", "umbrella", "robot", "hat", "book",
    ],
}

DEFAULT_CATEGORY = "object"

# 라벨 -> 아동 친화 애칭 사전
NAME_SUGGESTIONS: dict[str, str] = {
    "해": "햇살이", "태양": "햇살이", "sun": "햇살이",
    "달": "달님이", "별": "반짝이", "star": "반짝이",
    "나무": "푸르미", "tree": "푸르미", "꽃": "꽃송이",
    "구름": "몽실이", "cloud": "몽실이", "무지개": "알록이",
    "비행기": "붕붕이", "airplane": "붕붕이", "plane": "붕붕이",
    "자동차": "부릉이", "차": "부릉이", "car": "부릉이",
    "기차": "칙칙이", "train": "칙칙이", "배": "둥둥이",
    "로켓": "슝슝이", "rocket": "슝슝이", "공": "통통이",
    "ball": "통통이", "풍선": "둥실이", "로봇": "삐삐",
    "robot": "삐삐", "집": "포근이", "우산": "촉촉이",
    "강아지": "멍멍이", "dog": "멍멍이", "고양이": "야옹이",
    "cat": "야옹이", "토끼": "깡총이", "rabbit": "깡총이",
    "곰": "포근곰", "bear": "포근곰", "공룡": "쿵쿵이",
    "dinosaur": "쿵쿵이", "새": "짹짹이", "bird": "짹짹이",
    "나비": "나풀이", "butterfly": "나풀이", "물고기": "뽀글이",
    "fish": "뽀글이",
}

# 사전에 없는 라벨의 카테고리별 기본 이름
CATEGORY_NAME_FALLBACK: dict[str, str] = {
    "person": "방긋이",
    "animal": "동물친구",
    "vehicle": "씽씽이",
    "nature": "자연친구",
    "object": "동이",
}

# 의인화가 필요한 카테고리
PERSONIFIED_CATEGORIES = {"vehicle", "nature", "object"}

# 카테고리별 기본 성격
DEFAULT_PERSONALITY: dict[str, str] = {
    "person": "밝음",
    "animal": "장난꾸러기",
    "vehicle": "씩씩함",
    "nature": "다정함",
    "object": "호기심 많음",
}

# 발화에서 이름으로 오인하면 안 되는 조사·접속어
_SPEECH_STOPWORDS = {
    "그리고", "그래서", "은", "는", "이", "가", "을", "를",
    "와", "과", "도", "에", "에서", "하고", "랑", "이랑",
}

# 색 표기형 -> 정규형
COLOR_WORDS: dict[str, str] = {
    "빨간": "빨강", "빨강": "빨강", "빨간색": "빨강", "붉은": "빨강",
    "파란": "파랑", "파랑": "파랑", "파란색": "파랑", "푸른": "파랑",
    "노란": "노랑", "노랑": "노랑", "노란색": "노랑",
    "초록": "초록", "초록색": "초록", "녹색": "초록",
    "보라": "보라", "보라색": "보라",
    "분홍": "분홍", "분홍색": "분홍", "핑크": "분홍",
    "하얀": "하양", "하양": "하양", "흰": "하양", "하얀색": "하양",
    "검은": "검정", "검정": "검정", "까만": "검정", "검은색": "검정",
    "주황": "주황", "주황색": "주황",
    "하늘색": "하늘색", "갈색": "갈색", "회색": "회색",
    "금색": "금색", "은색": "은색",
}

# 크기 수식어 (긴 것 우선)
SIZE_WORDS: list[str] = [
    "커다란", "거대한", "조그마한", "조그만", "쪼끄만", "자그마한", "작은", "큰",
]

# 외형 특징 수식어
FEATURE_WORDS: list[str] = [
    "날개 달린", "날개달린", "뿔 있는", "뿔있는", "안경 쓴", "안경쓴",
    "모자 쓴", "모자쓴", "줄무늬", "점박이", "털복숭이", "반짝이는",
    "꼬리 긴", "무늬 있는",
]

# 조사 접미사 (긴 것 우선)
_PARTICLES: tuple[str, ...] = (
    "이랑", "에게", "에서", "한테", "이가", "가", "이", "은", "는",
    "을", "를", "와", "과", "도", "에", "랑", "의", "야", "아",
)

# 서술격 조사·종결 어미·연결어미 (긴 것 우선)
_COPULAS: tuple[str, ...] = (
    "이라고 해", "라고 해", "이라고해", "라고해", "이에요", "예요",
    "입니다", "이고", "이며", "이야", "이란다", "란다", "이라", "이자", "이다", "야", "다", "임",
)

# 1글자 연결어미. 이름을 훼손할 수 있으므로 남는 글자가 2자 이상일 때만 제거한다.
_BARE_CONNECTIVES: tuple[str, ...] = ("고", "며")

# 목적격·처소격·도구격 조사 (이름 후보에서 제외)
_OBJECT_PARTICLE_SUFFIXES: tuple[str, ...] = (
    "을", "를", "에서", "에게", "한테", "으로", "로", "에", "의", "과", "와",
)

# 동사·형용사 종결/연결 어미 (이름 후보에서 제외)
_VERB_ENDING_SUFFIXES: tuple[str, ...] = (
    "았어요", "었어요", "했어요", "어요", "아요", "여요", "해요", "네요",
    "았어", "었어", "했어", "겠어", "았다", "었다", "한다", "합니다",
    "습니다", "니다", "더라", "구나", "하고", "면서", "지만", "는데",
    "았지", "었지", "자",
)

# 주인공 명시 패턴 (캡처그룹 1 = 주인공 구절)
EXPLICIT_PROTAGONIST_PATTERNS: list[re.Pattern] = [
    re.compile(r"주인공(?:은|이|는)\s*(.+?)\s*$"),
    re.compile(r"(.+?)(?:이|가)\s+주인공"),
    re.compile(r"(.+?)\s*에\s*대한\s*이야기"),
    re.compile(r"(.+?)\s*(?:의)?\s*이야기(?:야|예요|를|다|입니다)?\s*$"),
    re.compile(r"(.+?)\s*(?:이|가)?\s*나오는"),
    re.compile(r"(.+?)\s*얘기(?:야|예요|를|다)?\s*$"),
]


def _build_species_vocab() -> list[str]:
    """CATEGORY_RULES에서 한글 2글자 이상 키워드를 모아 길이 내림차순 정렬."""
    words: set[str] = set()
    for kw_list in CATEGORY_RULES.values():
        for kw in kw_list:
            # 한글 2글자 이상만 (오탐 방지)
            if re.fullmatch(r"[가-힣]{2,}", kw):
                words.add(kw)
    return sorted(words, key=len, reverse=True)


_SPECIES_VOCAB: list[str] = _build_species_vocab()


# 이름 후보 토큰에서 제거할 문장부호
_PUNCT_CHARS = ".,!?~…\"'()[]「」『』·"


def _strip_suffixes(token: str) -> str:
    """조사/어미 접미사를 1회씩 제거하고 strip. 빈 결과면 원본 반환."""
    stripped = token.strip()
    if not stripped:
        return stripped
    punct_stripped = stripped.strip(_PUNCT_CHARS)
    if not punct_stripped:
        return stripped
    stripped = punct_stripped
    for suffix in _COPULAS:
        if stripped.endswith(suffix):
            candidate = stripped[: -len(suffix)].strip()
            if candidate:
                stripped = candidate
            break
    for connective in _BARE_CONNECTIVES:
        if stripped.endswith(connective) and len(stripped) - len(connective) >= 2:
            candidate = stripped[: -len(connective)].strip()
            if candidate:
                stripped = candidate
            break
    for suffix in _PARTICLES:
        if stripped.endswith(suffix):
            candidate = stripped[: -len(suffix)].strip()
            if candidate:
                stripped = candidate
            break
    return stripped or token.strip()


def _find_species(phrase: str) -> str:
    """구절에 포함된 가장 긴 종류 단어를 반환합니다(없으면 빈 문자열)."""
    if not isinstance(phrase, str) or not phrase:
        return ""
    for species in _SPECIES_VOCAB:
        if species in phrase:
            return species
    return ""


def _is_name_like(raw_token: str, cleaned: str) -> bool:
    """토큰이 고유명사(이름)로 볼 만한지 판정합니다."""
    try:
        if not cleaned or len(cleaned) < 1 or len(cleaned) > 4:
            return False
        if not re.fullmatch(r"[가-힣]+", cleaned):
            return False
        if (
            cleaned in _SPEECH_STOPWORDS
            or cleaned in _SPECIES_VOCAB
            or cleaned in COLOR_WORDS
            or cleaned in SIZE_WORDS
            or cleaned in _PARTICLES
            or cleaned in _COPULAS
        ):
            return False
        if any(raw_token.endswith(suffix) for suffix in _OBJECT_PARTICLE_SUFFIXES):
            return False
        if any(raw_token.endswith(suffix) for suffix in _VERB_ENDING_SUFFIXES):
            return False
        # 보통명사·부사(함께/인형/친구 …)는 고유명사로 보지 않는다
        if is_generic_name(cleaned):
            return False
        return True
    except Exception:  # pragma: no cover - 방어적 처리
        return False


def _parse_phrase(phrase: str) -> dict:
    """구절에서 색/크기/특징/종류/이름을 분해합니다."""
    result: dict = {"name": None, "species": None, "color": None, "modifiers": []}
    text = phrase.strip()
    if not text:
        return result

    # 특징 추출 (긴 것부터)
    for feat in sorted(FEATURE_WORDS, key=len, reverse=True):
        if feat in text:
            result["modifiers"].append(feat)
            text = text.replace(feat, "", 1)

    # 색상 추출 (첫 매치만)
    for color_key in sorted(COLOR_WORDS.keys(), key=len, reverse=True):
        if color_key in text:
            result["color"] = COLOR_WORDS[color_key]
            text = text.replace(color_key, "", 1)
            break

    # 크기 추출
    for size_word in SIZE_WORDS:
        if size_word in text:
            result["modifiers"].append(size_word)
            text = text.replace(size_word, "", 1)

    # 종류 추출
    species = _find_species(text)
    if species:
        result["species"] = species
        text = text.replace(species, "", 1)

    # 남은 토큰에서 이름 추출
    remainder = text.strip()
    if remainder:
        tokens = [t for t in re.split(r"\s+", remainder) if t]
        # 한국어 어순상 뒤쪽 토큰이 고유명사일 확률이 높아 역순으로 훑습니다
        for token in reversed(tokens):
            raw = token.strip(_PUNCT_CHARS) or token
            cleaned = _strip_suffixes(raw)
            if _is_name_like(raw, cleaned):
                result["name"] = cleaned
                break
    return result


def detect_explicit_protagonist(text: str) -> dict | None:
    """규칙 기반 주인공 명시 탐지. 절대 예외를 던지지 않습니다."""
    try:
        if not text or not text.strip():
            return None
        original_text = text.strip()

        # Tier A: 명시적 패턴 (confidence 0.9)
        sentences = re.split(r"(?<=[.!?…])\s*", original_text)
        sentences = [s.strip().rstrip(".!?…") for s in sentences if s.strip()]
        if not sentences:
            sentences = [original_text]
        for sentence in sentences:
            for pattern in EXPLICIT_PROTAGONIST_PATTERNS:
                match = pattern.search(sentence)
                if match:
                    parsed = _parse_phrase(match.group(1))
                    if parsed["species"] or parsed["name"]:
                        parsed["confidence"] = 0.9
                        parsed["method"] = "rule"
                        return parsed

        # Tier B: '종류 + 이름' 결합형 (confidence 0.8)
        tokens = re.split(r"\s+", original_text)
        for i, token in enumerate(tokens):
            token_clean = _strip_suffixes(token)
            if token_clean in _SPECIES_VOCAB and i + 1 < len(tokens):
                next_token = _strip_suffixes(tokens[i + 1])
                if _is_name_like(tokens[i + 1], next_token):
                    parsed = {
                        "name": next_token,
                        "species": token_clean,
                        "color": None,
                        "modifiers": [],
                    }
                    # 앞쪽 토큰에서 색·수식어 수집
                    for prev_token in tokens[:i]:
                        for color_key in COLOR_WORDS:
                            if color_key in prev_token:
                                parsed["color"] = COLOR_WORDS[color_key]
                                break
                        for feat in FEATURE_WORDS:
                            if feat in prev_token:
                                parsed["modifiers"].append(feat)
                    parsed["confidence"] = 0.8
                    parsed["method"] = "rule"
                    return parsed

        # Tier C: 종류만 (confidence 0.6)
        species = _find_species(original_text)
        if species:
            parsed = {"name": None, "species": species, "color": None, "modifiers": []}
            for color_key in COLOR_WORDS:
                if color_key in original_text:
                    parsed["color"] = COLOR_WORDS[color_key]
                    break
            for feat in FEATURE_WORDS:
                if feat in original_text:
                    parsed["modifiers"].append(feat)
            parsed["confidence"] = 0.6
            parsed["method"] = "rule"
            return parsed

        return None
    except Exception:  # pragma: no cover - 방어적 처리
        return None


ENGINE_NAME = "protagonist"
PROMPT_NAME = "hint_ko"

PROTAGONIST_HINT_PROMPT = """너는 3~9세 아이의 발화에서 이야기의 주인공이 명시적으로 지목되었는지 판별하는 전문가다.

아이 나이: {{child_age}}세
발화: "{{text}}"

판별 규칙:
- 주인공이 명시적으로 지목된 경우에만 has_explicit_protagonist=true 로 한다.
- 단순히 등장하는 사물·배경의 나열은 false 로 한다.
- species(종류)는 보통명사 한 단어로 적는다. (예: 로봇, 강아지, 자동차)
- name(이름)은 고유한 이름이 실제로 불린 경우에만 적고, 없으면 null 로 둔다.
- color, visual_details 는 발화에 근거가 있을 때만 채우고 없으면 null 로 둔다.
- personality_hints 는 발화에서 드러난 성격 단서를 짧은 한국어 낱말로 적는다.

출력은 다음 JSON 스키마만 포함하세요:
{"has_explicit_protagonist": true, "name": "이름 또는 null", "species": "종류 또는 null", "color": "색 또는 null", "visual_details": "생김새 묘사 또는 null", "personality_hints": ["성격1"], "confidence": 0.0}

JSON만 출력하고 다른 텍스트는 없어야 합니다."""


def ensure_prompt(db) -> Any:
    """주인공 명시 탐지 프롬프트를 보장합니다(멱등)."""
    svc = PromptService(db)
    try:
        pv = svc.get_active(ENGINE_NAME, PROMPT_NAME)
        if pv.template == PROTAGONIST_HINT_PROMPT:
            return pv
    except PromptNotFoundError:
        pass
    new_pv = svc.register(
        ENGINE_NAME,
        PROMPT_NAME,
        PROTAGONIST_HINT_PROMPT,
        changelog="주인공 명시 탐지 프롬프트 최초 등록",
    )
    return svc.activate(ENGINE_NAME, PROMPT_NAME, new_pv.version)


async def infer_protagonist_from_text(db, router, text, *, child_age=None) -> dict | None:
    """LLM 보조 주인공 명시 탐지. 실패 시 예외 없이 None을 반환합니다."""
    if router is None or not text:
        return None

    text_str = str(text)
    age_str = str(child_age if child_age is not None else 5)

    try:
        if db is not None:
            try:
                ensure_prompt(db)
                rendered, _pv = PromptService(db).get_rendered(
                    ENGINE_NAME, PROMPT_NAME, {"text": text_str, "child_age": age_str}
                )
            except Exception:
                rendered = PROTAGONIST_HINT_PROMPT.replace("{{text}}", text_str).replace(
                    "{{child_age}}", age_str
                )
        else:
            rendered = PROTAGONIST_HINT_PROMPT.replace("{{text}}", text_str).replace(
                "{{child_age}}", age_str
            )
    except Exception:  # pragma: no cover - 방어적 처리
        return None

    try:
        result = await router.complete(
            system=rendered, user=text_str, temperature=0.2, json_mode=True
        )
        parsed = json.loads(result.text)
    except Exception:
        try:
            result = await router.complete(
                system=rendered, user=text_str, temperature=0.2, json_mode=True
            )
            parsed = json.loads(result.text)
        except Exception:
            return None

    if not isinstance(parsed, dict) or not parsed.get("has_explicit_protagonist"):
        return None

    def _norm_str(val):
        s = str(val).strip() if val is not None else ""
        return s if s else None

    def _norm_float(val, default=0.7):
        try:
            return max(0.0, min(1.0, float(val)))
        except (ValueError, TypeError):
            return default

    name = _norm_str(parsed.get("name"))
    raw_species = _norm_str(parsed.get("species"))
    species = None if raw_species is None else _find_species(raw_species) or raw_species
    color = _norm_str(parsed.get("color"))
    visual = _norm_str(parsed.get("visual_details"))

    personality = parsed.get("personality_hints", [])
    if not isinstance(personality, list):
        personality = []
    personality = [_norm_str(p) for p in personality if _norm_str(p)]

    if species is None and name is None:
        return None

    return {
        "name": name,
        "species": species,
        "color": color,
        "visual_details": visual,
        "modifiers": [],
        "personality_hints": personality,
        "confidence": _norm_float(parsed.get("confidence")),
        "method": "llm",
    }


def _normalize(text: Any) -> str:
    """문자열을 소문자로 바꾸고 모든 공백(내부 포함)을 제거합니다."""
    if text is None:
        return ""
    return "".join(str(text).lower().split())


def classify_label(label: str) -> str:
    """라벨을 카테고리로 분류합니다(부분 문자열 매칭, 대소문자·공백 무시)."""
    normalized = _normalize(label)
    if not normalized:
        return DEFAULT_CATEGORY

    for category in sorted(CATEGORY_PRIORITY, key=lambda c: CATEGORY_PRIORITY[c]):
        keywords = CATEGORY_RULES.get(category, [])
        for keyword in sorted(keywords, key=len, reverse=True):
            kw = _normalize(keyword)
            if not kw:
                continue
            if len(kw) == 1:
                # 한 글자 키워드는 정확히 일치할 때만 매칭(오분류 방지)
                if normalized == kw:
                    return category
                continue
            if kw in normalized:
                return category
            # 라벨이 키워드의 일부인 경우는 라벨이 2글자 이상일 때만 허용
            if len(normalized) >= 2 and normalized in kw:
                return category

    return DEFAULT_CATEGORY


def _name_from_speech(label: str, speech: Optional["SpeechIntent"]) -> str:
    """아이 발화에서 그 대상의 이름이 이미 언급되었는지 찾습니다."""
    if speech is None:
        return ""

    norm_label = _normalize(label)
    if not norm_label:
        return ""

    # 1) key_elements: "토끼 토토" 처럼 라벨 + 이름이 붙어 있는 경우
    try:
        elements = getattr(speech, "key_elements", None) or []
    except Exception:  # pragma: no cover - 방어적 처리
        elements = []

    for elem in elements:
        if not isinstance(elem, str):
            continue
        elem_norm = _normalize(elem)
        if not elem_norm or elem_norm == norm_label:
            continue
        if norm_label in elem_norm and len(elem_norm) > len(norm_label):
            leftover = elem_norm.replace(norm_label, "", 1).strip()
            if leftover and 1 <= len(leftover) <= 4 and leftover not in _SPEECH_STOPWORDS:
                if not is_generic_name(leftover, label):
                    return leftover

    # 2) cleaned_text: 라벨 바로 다음 토큰이 짧은 고유명사인 경우
    try:
        text = getattr(speech, "cleaned_text", None) or ""
    except Exception:  # pragma: no cover - 방어적 처리
        text = ""

    if not isinstance(text, str) or not text.strip():
        return ""

    tokens = text.split()
    for idx, token in enumerate(tokens):
        if _normalize(token) != norm_label:
            continue
        if idx + 1 >= len(tokens):
            continue
        nxt = tokens[idx + 1].strip()
        if nxt and 1 <= len(nxt) <= 4 and nxt not in _SPEECH_STOPWORDS:
            if not is_generic_name(nxt, label):
                return nxt

    return ""


def suggest_name(label: str, category: str, *, speech: Optional["SpeechIntent"] = None) -> str:
    """대상에 어울리는 아동 친화 이름을 규칙 기반으로 제안합니다."""
    if speech is not None:
        speech_name = _name_from_speech(label, speech)
        if speech_name:
            return speech_name

    normalized = _normalize(label)
    if normalized in NAME_SUGGESTIONS:
        return NAME_SUGGESTIONS[normalized]

    stripped = str(label).strip() if label else ""

    if category == "object":
        return f"{stripped[0]}동이" if stripped else "동이"
    if category == "person":
        return "방긋이"
    if category == "animal":
        return f"{stripped}친구" if stripped else "동물친구"
    if category == "vehicle":
        return "씽씽이"
    if category == "nature":
        return "자연친구"
    return CATEGORY_NAME_FALLBACK.get(category, "동이")


MULTICOLOR_TOKENS: tuple[str, ...] = (
    "무지개", "무지갯빛", "무지개색", "알록달록", "알록달록한", "여러 색", "여러색",
    "여러가지 색", "다채", "총천연색", "칠색", "rainbow", "multicolor", "multi-color",
    "multicolour", "colorful", "colourful", "iridescent", "prismatic",
)


def color_to_text(value: Any) -> str:
    """color 값(문자열/리스트/None)을 사람이 읽는 한 줄 문자열로 정규화한다."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        seen = []
        result = []
        for item in value:
            if isinstance(item, str) and item.strip():
                stripped = item.strip()
                if stripped not in seen:
                    seen.append(stripped)
                    result.append(stripped)
        return ", ".join(result)
    return ""


def is_multicolor(value: Any) -> bool:
    """색 값 또는 immutable dict가 다색인지 판정한다."""
    if isinstance(value, dict):
        if value.get("multicolor") in (True, "true", "True"):
            return True
        value = value.get("color")
    if isinstance(value, (list, tuple)):
        valid = [v.strip() for v in value if isinstance(v, str) and v.strip()]
        if len(valid) >= 3:
            return True
        return any(is_multicolor(v) for v in valid)
    if isinstance(value, str):
        lowered = value.lower()
        return any(token in lowered for token in MULTICOLOR_TOKENS)
    return False


def resolve_character_color(
    label: str,
    colors: Optional[list[str]] = None,
) -> tuple[str, list[str], bool]:
    """(color_text, palette, multicolor) 를 돌려준다."""
    # 유효한 색 후보 수집 (중복 제거)
    all_candidates = []
    if colors:
        seen = set()
        for c in colors:
            if isinstance(c, str) and c.strip():
                stripped = c.strip()
                if stripped not in seen:
                    seen.add(stripped)
                    all_candidates.append(stripped)

    # 구체 색만 필터링 (다색 토큰 제외)
    concrete_colors = [c for c in all_candidates if not is_multicolor(c)]

    label_str = str(label).strip() if label else ""

    # 다색 판정 (모든 후보 기준)
    if label_str and is_multicolor(label_str):
        multicolor = True
    elif any(is_multicolor(c) for c in all_candidates):
        multicolor = True
    elif len(concrete_colors) >= 3:
        multicolor = True
    else:
        multicolor = False

    if not multicolor:
        color_text = concrete_colors[0] if concrete_colors else "알록달록한 색"
        return color_text, [], multicolor

    # 다색일 때
    combined = label_str + " " + " ".join(all_candidates)
    lowered = combined.lower()
    if "무지개" in lowered or "rainbow" in lowered:
        color_text = "무지개색"
    else:
        color_text = "알록달록한 여러 색"

    return color_text, concrete_colors, multicolor


def personification_traits(
    category: str,
    label: str,
    colors: Optional[list[str]] = None,
) -> tuple[dict, dict]:
    """캐릭터의 immutable/mutable 특성을 생성합니다. 사물·자연·탈것은 의인화합니다."""
    label_str = str(label).strip() if label else ""
    if not label_str:
        label_str = "이야기 친구"

    main_color, palette, multicolor = resolve_character_color(label_str, colors)

    immutable: dict[str, Any] = {
        "species": label_str,
        "color": main_color,
    }

    if multicolor:
        immutable["multicolor"] = True
    if palette:
        immutable["palette"] = ", ".join(palette)

    if category in PERSONIFIED_CATEGORIES:
        immutable["visual"] = f"둥근 눈과 웃는 표정이 있는 의인화된 {label_str}"
        immutable["personification"] = True
    else:
        # 사람·동물은 실제 특징 위주(의인화 키 없음)
        immutable["visual"] = f"{main_color} {label_str}"

    mutable: dict[str, str] = {
        "personality": DEFAULT_PERSONALITY.get(category, "호기심 많음"),
        "likes": "",
        "friend": "",
    }

    return immutable, mutable


@dataclass
class ProtagonistPick:
    """선정된 주인공 정보를 담습니다."""

    source: str
    label: str
    category: str
    suggested_name: str
    immutable: dict = field(default_factory=dict)
    mutable: dict = field(default_factory=dict)
    confidence: float = 0.0
    reason: str = ""
    # 그림에 참조가 없어 삽화 엔진이 텍스트 기반 캐릭터 시트를 만들어야 함을 알리는 플래그
    needs_visual_generation: bool = False

    def to_dict(self) -> dict:
        """모든 필드를 일반 dict로 반환합니다."""
        return {
            "source": self.source,
            "label": self.label,
            "category": self.category,
            "suggested_name": self.suggested_name,
            "immutable": self.immutable,
            "mutable": self.mutable,
            "confidence": self.confidence,
            "reason": self.reason,
            "needs_visual_generation": self.needs_visual_generation,
        }


def _safe_get(obj: Any, key: str, default: Any = None) -> Any:
    """dict 또는 객체에서 안전하게 값을 가져옵니다."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        return getattr(obj, key, default)
    except Exception:  # pragma: no cover - 방어적 처리
        return default


def _extract_character_info(char: dict) -> tuple[str, str, dict, dict]:
    """bible 캐릭터 항목에서 (이름, 종, immutable, mutable)을 추출합니다."""
    name = str(_safe_get(char, "name", "") or "").strip()

    canonical = _safe_get(char, "canonical_desc", {})
    if not isinstance(canonical, dict):
        canonical = {}

    immutable = _safe_get(char, "immutable", None)
    if not isinstance(immutable, dict):
        immutable = canonical.get("immutable", {})
    if not isinstance(immutable, dict):
        immutable = {}

    mutable = _safe_get(char, "mutable", None)
    if not isinstance(mutable, dict):
        mutable = canonical.get("mutable", {})
    if not isinstance(mutable, dict):
        mutable = {}

    species = str(immutable.get("species", name) or name).strip()
    return name, species, immutable, mutable


def _matches_text(text: str, name: str, species: str) -> bool:
    """텍스트에 캐릭터 이름 또는 종이 등장하는지 확인합니다(정규화 부분 문자열)."""
    norm_text = _normalize(text)
    if not norm_text:
        return False
    norm_name = _normalize(name)
    if norm_name and (norm_name in norm_text or norm_text in norm_name):
        return True
    norm_species = _normalize(species)
    if norm_species and (norm_species in norm_text or norm_text in norm_species):
        return True
    return False


@dataclass
class _Candidate:
    """주인공 후보를 추적하는 내부 데이터 클래스입니다."""

    display: str
    order: int
    max_conf: float = 0.0
    indices: set = field(default_factory=set)

    @property
    def artwork_count(self) -> int:
        """이 후보가 등장한 원화 장수(최소 1)."""
        return len(self.indices) or 1


def build_virtual_protagonist(hint: dict, *, child_age: Optional[int] = None) -> ProtagonistPick:
    """발화에 명시된 주인공을 그림 없이 가상 생성합니다."""
    if not isinstance(hint, dict):
        hint = {}

    # 이름을 종족으로 쓰면 "초록 폴짝", "보라 뽀글"처럼 존재하지 않는 종족을 그리라고
    # 지시하게 된다. 사전을 늘려도 미지의 종족은 계속 나오므로 이름 폴백 자체를 없앤다.
    species = hint.get("species") or "친구"
    species = str(species).strip()
    if not species:
        species = "친구"

    category = classify_label(species)
    color = hint.get("color") or "알록달록한 색"

    immutable, mutable = personification_traits(category, species, [color])
    # personification_traits가 다색 여부를 판정해 color/palette/multicolor를 채운다.
    # 발화 힌트 색을 그대로 덮어쓰면 무지개 같은 다색이 단일색으로 되돌아가므로 재사용한다.
    color = immutable["color"]

    modifiers = [
        m.strip() for m in (hint.get("modifiers") or []) if isinstance(m, str) and m.strip()
    ]

    if category in PERSONIFIED_CATEGORIES:
        immutable["visual"] = f"{color} 몸통에 둥근 눈과 웃는 표정이 있는 의인화된 {species}"
        immutable["personification"] = True
    else:
        immutable["visual"] = f"{color} {species}"

    if modifiers:
        immutable["visual"] = immutable["visual"] + " (" + ", ".join(modifiers) + ")"
        immutable["modifiers"] = modifiers

    visual_details = hint.get("visual_details")
    if isinstance(visual_details, str) and visual_details.strip():
        immutable["visual_details"] = visual_details.strip()

    hints = [
        h.strip() for h in (hint.get("personality_hints") or []) if isinstance(h, str) and h.strip()
    ]
    if hints:
        mutable["personality"] = ", ".join(hints[:2])

    name = hint.get("name") if isinstance(hint.get("name"), str) else None
    if not name:
        name = suggest_name(species, category)

    raw_conf = hint.get("confidence", 0.6)
    try:
        raw_conf = float(raw_conf)
    except (TypeError, ValueError):
        raw_conf = 0.6
    confidence = float(round(min(0.95, max(0.3, raw_conf)), 3))

    return ProtagonistPick(
        source="speech",
        label=species,
        category=category,
        suggested_name=name,
        immutable=immutable,
        mutable=mutable,
        confidence=confidence,
        reason="발화에 명시된 주인공, 그림에 없어 가상 생성",
        needs_visual_generation=True,
    )


def _gather_haystacks(analyses, speech) -> list[str]:
    """원화·발화에서 탐색 대상 텍스트를 수집합니다."""
    haystacks: list[str] = []
    if analyses:
        for analysis in analyses:
            if analysis is None:
                continue
            try:
                objs = getattr(analysis, "objects", None)
                if objs:
                    for obj in objs:
                        if isinstance(obj, dict):
                            label = str(obj.get("label", "")).strip()
                            if label:
                                haystacks.append(label)
            except Exception:  # pragma: no cover - 방어적 처리
                pass
            try:
                scene = getattr(analysis, "scene_guess", None)
                if scene and isinstance(scene, str) and scene.strip():
                    haystacks.append(scene.strip())
            except Exception:  # pragma: no cover - 방어적 처리
                pass
    if speech is not None:
        try:
            cleaned = getattr(speech, "cleaned_text", None)
            if cleaned and isinstance(cleaned, str) and cleaned.strip():
                haystacks.append(cleaned.strip())
        except Exception:  # pragma: no cover - 방어적 처리
            pass
        try:
            intent = getattr(speech, "intent", None)
            if intent and isinstance(intent, str) and intent.strip():
                haystacks.append(intent.strip())
        except Exception:  # pragma: no cover - 방어적 처리
            pass
        try:
            elements = getattr(speech, "key_elements", None)
            if elements:
                for elem in elements:
                    if isinstance(elem, str) and elem.strip():
                        haystacks.append(elem.strip())
        except Exception:  # pragma: no cover - 방어적 처리
            pass
    return haystacks


def _matches_name(text, name) -> bool:
    """캐릭터 이름이 텍스트에 실제로 등장하는지 확인합니다(종류·카테고리는 보지 않음)."""
    if not text or not name:
        return False
    norm_text = _normalize(text)
    norm_name = _normalize(name)
    if not norm_text or not norm_name:
        return False
    if len(norm_name) >= 2:
        return norm_name in norm_text
    return norm_name == norm_text


def _pick_from_bible(bible_characters, haystacks) -> Optional[ProtagonistPick]:
    """Story Bible의 기존 캐릭터가 그림/발화에 등장하는지 확인합니다(이름/별칭으로만 매칭)."""
    if not bible_characters:
        return None
    for char in bible_characters:
        if not isinstance(char, dict):
            continue
        try:
            name, species, immutable, mutable = _extract_character_info(char)
        except Exception:  # pragma: no cover - 방어적 처리
            continue
        if not name:
            continue
        aliases = [name]
        if isinstance(char.get("aliases"), list):
            aliases.extend([a for a in char.get("aliases") if isinstance(a, str)])
        if isinstance(immutable.get("aliases"), list):
            aliases.extend([a for a in immutable.get("aliases") if isinstance(a, str)])
        if any(_matches_name(h, alias) for h in haystacks for alias in aliases):
            return ProtagonistPick(
                source="bible",
                label=name,
                category=classify_label(species or name),
                suggested_name=name,
                immutable=copy.deepcopy(immutable),
                mutable=copy.deepcopy(mutable),
                confidence=0.95,
                reason=f"기존 캐릭터 '{name}'이(가) 그림/발화에 등장합니다",
            )
    return None


def _collect_artwork(analyses) -> tuple[dict[str, _Candidate], list[str]]:
    """여러 원화의 objects·colors를 합산합니다."""
    merged_colors: list[str] = []
    seen_colors: set[str] = set()
    candidates: dict[str, _Candidate] = {}
    order_counter = 0
    if analyses:
        for ai, analysis in enumerate(analyses):
            if analysis is None:
                continue
            try:
                colors = getattr(analysis, "colors", None)
                if colors:
                    for color in colors:
                        if isinstance(color, str) and color.strip():
                            norm = _normalize(color)
                            if norm and norm not in seen_colors:
                                seen_colors.add(norm)
                                merged_colors.append(color.strip())
            except Exception:  # pragma: no cover - 방어적 처리
                pass
            try:
                objs = getattr(analysis, "objects", None)
                if objs:
                    for entry in objs:
                        if not isinstance(entry, dict):
                            continue
                        label = str(entry.get("label", "")).strip()
                        if not label:
                            continue
                        conf = entry.get("confidence", 0.0)
                        if not isinstance(conf, (int, float)) or isinstance(conf, bool):
                            conf = 0.0
                        conf = float(conf)
                        key = _normalize(label)
                        if key not in candidates:
                            candidates[key] = _Candidate(display=label, order=order_counter)
                            order_counter += 1
                        cand = candidates[key]
                        cand.indices.add(ai)
                        cand.max_conf = max(cand.max_conf, conf)
            except Exception:  # pragma: no cover - 방어적 처리
                pass
    return candidates, merged_colors


def _pick_from_artwork(candidates, merged_colors, speech) -> Optional[ProtagonistPick]:
    """원화 후보 중 가장 두드러진 대상을 주인공으로 고릅니다."""
    if not candidates:
        return None
    best = min(
        candidates.values(),
        key=lambda c: (
            CATEGORY_PRIORITY.get(classify_label(c.display), 5),
            -c.artwork_count,
            -c.max_conf,
            c.order,
        ),
    )
    category = classify_label(best.display)
    immutable, mutable = personification_traits(category, best.display, merged_colors)
    confidence = float(round(min(0.9, max(0.3, best.max_conf)), 3))
    return ProtagonistPick(
        source="artwork",
        label=best.display,
        category=category,
        suggested_name=suggest_name(best.display, category, speech=speech),
        immutable=immutable,
        mutable=mutable,
        confidence=confidence,
        reason=f"그림에서 가장 두드러진 대상({best.display}, {category})을 주인공으로 선정했습니다",
    )


def _pick_from_speech_implicit(speech) -> Optional[ProtagonistPick]:
    """발화의 암시적 요소(key_elements)에서 주인공을 고릅니다."""
    if speech is None:
        return None
    speech_cands: list[_Candidate] = []
    try:
        elements = getattr(speech, "key_elements", None)
        if elements:
            base_conf = getattr(speech, "confidence", 0.5)
            if not isinstance(base_conf, (int, float)) or isinstance(base_conf, bool):
                base_conf = 0.5
            base_conf = float(base_conf)
            for idx, elem in enumerate(elements):
                if isinstance(elem, str) and elem.strip():
                    speech_cands.append(
                        _Candidate(display=elem.strip(), order=idx, max_conf=base_conf)
                    )
    except Exception:  # pragma: no cover - 방어적 처리
        pass
    if not speech_cands:
        return None
    best = min(
        speech_cands,
        key=lambda c: (
            CATEGORY_PRIORITY.get(classify_label(c.display), 5),
            -c.artwork_count,
            -c.max_conf,
            c.order,
        ),
    )
    category = classify_label(best.display)
    immutable, mutable = personification_traits(category, best.display, None)
    confidence = float(round(min(0.9, max(0.3, best.max_conf)), 3))
    return ProtagonistPick(
        source="speech_implicit",
        label=best.display,
        category=category,
        suggested_name=suggest_name(best.display, category, speech=speech),
        immutable=immutable,
        mutable=mutable,
        confidence=confidence,
        reason=f"발화에서 암시된 '{best.display}'을(를) 주인공으로 선정했습니다",
    )


def _pick_preset(child_age) -> ProtagonistPick:
    """연령대에 맞는 프리셋 기본 캐릭터를 사용합니다."""
    try:
        presets = get_presets(child_age)
    except Exception:  # pragma: no cover - 방어적 처리
        presets = []
    if presets and isinstance(presets[0], dict):
        preset = presets[0]
        p_imm = preset.get("immutable") if isinstance(preset.get("immutable"), dict) else {}
        p_mut = preset.get("mutable") if isinstance(preset.get("mutable"), dict) else {}
        name = str(preset.get("name", "방긋이"))
        species = str(p_imm.get("species", name) or name)
        return ProtagonistPick(
            source="preset",
            label=species,
            category=classify_label(species),
            suggested_name=name,
            immutable=copy.deepcopy(p_imm),
            mutable=copy.deepcopy(p_mut),
            confidence=0.3,
            reason=f"그림과 발화에서 주인공을 찾지 못해 기본 캐릭터 '{name}'을(를) 사용합니다",
        )
    return ProtagonistPick(
        source="preset",
        label="친구",
        category="person",
        suggested_name="방긋이",
        immutable={"species": "친구", "color": "알록달록한 색", "visual": "알록달록한 색 친구"},
        mutable={"personality": "밝음", "likes": "", "friend": ""},
        confidence=0.3,
        reason="그림과 발화에서 주인공을 찾지 못해 기본 캐릭터 '친구'을(를) 사용합니다",
    )


def _apply_hint(hint, analyses, speech, child_age) -> ProtagonistPick:
    """발화에 명시된 주인공 힌트를 적용합니다(그림에 있으면 원화 참조)."""
    pick = build_virtual_protagonist(hint, child_age=child_age)

    try:
        candidates, merged_colors = _collect_artwork(analyses)
        has_hint_color = bool(hint.get("color")) if isinstance(hint, dict) else False

        matched = any(
            _matches_text(cand.display, pick.suggested_name, pick.label)
            for cand in candidates.values()
        )

        if matched:
            pick.needs_visual_generation = False
            pick.reason = "발화에 명시된 주인공이 그림에도 있어 원화를 참조합니다"
            if merged_colors and not has_hint_color:
                color, palette, multicolor = resolve_character_color(pick.label, merged_colors)
                pick.immutable["color"] = color
                if multicolor:
                    pick.immutable["multicolor"] = True
                else:
                    pick.immutable.pop("multicolor", None)
                if palette:
                    pick.immutable["palette"] = ", ".join(palette)
                else:
                    pick.immutable.pop("palette", None)
                if pick.category in PERSONIFIED_CATEGORIES:
                    pick.immutable["visual"] = (
                        f"{color} 몸통에 둥근 눈과 웃는 표정이 있는 의인화된 {pick.label}"
                    )
                    pick.immutable["personification"] = True
                else:
                    pick.immutable["visual"] = f"{color} {pick.label}"
    except Exception:  # pragma: no cover - 방어적 처리
        pass

    return pick


def _find_bible_by_name(bible_characters, name) -> Optional[ProtagonistPick]:
    """발화에 명시된 이름과 같은 Bible 캐릭터가 있으면 그 캐릭터를 재사용합니다."""
    if not bible_characters or not name:
        return None
    norm_name = _normalize(name)
    if not norm_name:
        return None
    for char in bible_characters:
        if not isinstance(char, dict):
            continue
        try:
            char_name, species, immutable, mutable = _extract_character_info(char)
        except Exception:  # pragma: no cover - 방어적 처리
            continue
        if not char_name:
            continue
        if _normalize(char_name) == norm_name:
            return ProtagonistPick(
                source="bible",
                label=char_name,
                category=classify_label(species or char_name),
                suggested_name=char_name,
                immutable=copy.deepcopy(immutable),
                mutable=copy.deepcopy(mutable),
                confidence=0.95,
                reason=f"발화에 명시된 '{char_name}'이(가) 기존 캐릭터라 재사용합니다",
            )
    return None


def _sanitize_pick(pick: ProtagonistPick) -> ProtagonistPick:
    """선정 결과의 suggested_name이 보통명사면 작명 로직으로 대체합니다.

    본문(동화 텍스트)이 이 이름을 그대로 쓰기 때문에 Bible 등록 시점보다 앞선
    이 지점에서 정화해야 "함께가 웃으며 말했어요" 같은 문장을 막을 수 있습니다.
    절대 예외를 던지지 않습니다(실패 시 원본 그대로).
    이미 Bible에서 가져온 캐릭터(source == "bible")는 이름이 DB와 일치해야 하므로
    정화하지 않고 그대로 반환합니다(본문·Bible 추적성 보존).
    """
    if pick is None:
        return pick
    try:
        # Bible에서 가져온 캐릭터는 이미 확정된 이름이므로 건드리지 않는다
        if getattr(pick, "source", None) == "bible":
            return pick

        immutable = pick.immutable if isinstance(pick.immutable, dict) else {}
        species = immutable.get("species") or pick.label
        fallback = suggest_name(pick.label, pick.category)
        safe = sanitize_character_name(pick.suggested_name, species, fallback=fallback)
        if safe is not None and safe != pick.suggested_name:
            original = pick.suggested_name
            pick.suggested_name = safe
            pick.reason = f"{pick.reason} (보통명사 '{original}' 대신 '{safe}'로 작명)"
    except Exception:  # pragma: no cover - 방어적 처리
        pass
    return pick


def _resolve(analyses, bible_characters, speech, child_age, hint) -> ProtagonistPick:
    """주인공을 선정한 뒤 보통명사 이름을 걸러 정화한 결과를 반환합니다."""
    pick = _resolve_raw(analyses, bible_characters, speech, child_age, hint)
    return _sanitize_pick(pick)


def _resolve_raw(analyses, bible_characters, speech, child_age, hint) -> ProtagonistPick:
    """새 우선순위대로 주인공을 결정합니다.

    ① 명시 이름이 Bible 캐릭터와 일치(재사용) ② 높은 확신도 명시 힌트(≥0.8)
    ③ Bible 기존 캐릭터가 이름으로 등장 ④ 낮은 확신도 힌트 ⑤ 원화 objects
    ⑥ 발화 암시 요소 ⑦ 프리셋
    """
    haystacks = _gather_haystacks(analyses, speech)

    # ① 발화에 명시된 이름이 Bible에 있으면 재사용(중복 생성 금지)
    if isinstance(hint, dict) and hint:
        hint_name = hint.get("name")
        if hint_name:
            reused = _find_bible_by_name(bible_characters, hint_name)
            if reused is not None:
                return reused

    # ② 높은 확신도 명시 힌트는 Bible 매칭보다 우선
    if isinstance(hint, dict) and hint:
        try:
            hint_conf = float(hint.get("confidence") or 0.0)
        except (TypeError, ValueError):
            hint_conf = 0.0
        if hint_conf >= 0.8 and (hint.get("name") or hint.get("species")):
            return _apply_hint(hint, analyses, speech, child_age)

    # ③ Bible 캐릭터가 그림·발화에 이름으로 등장
    bible_pick = _pick_from_bible(bible_characters, haystacks)
    if bible_pick is not None:
        return bible_pick

    # ④ 낮은 확신도 명시 힌트
    if isinstance(hint, dict) and hint:
        return _apply_hint(hint, analyses, speech, child_age)

    candidates, merged_colors = _collect_artwork(analyses)
    artwork_pick = _pick_from_artwork(candidates, merged_colors, speech)
    if artwork_pick is not None:
        return artwork_pick

    speech_pick = _pick_from_speech_implicit(speech)
    if speech_pick is not None:
        return speech_pick

    return _pick_preset(child_age)


def _text_source(speech, text) -> str:
    """주인공 명시 탐지에 쓸 원문 텍스트를 결정합니다."""
    if isinstance(text, str) and text.strip():
        return text.strip()
    if speech is not None:
        try:
            cleaned = getattr(speech, "cleaned_text", None)
            if cleaned and isinstance(cleaned, str) and cleaned.strip():
                return cleaned.strip()
        except Exception:  # pragma: no cover - 방어적 처리
            pass
    return ""


def choose_protagonist(
    analyses: Optional[list["ArtworkAnalysis"]],
    *,
    bible_characters: Optional[list[dict]] = None,
    speech: Optional["SpeechIntent"] = None,
    child_age: Optional[int] = None,
    text: Optional[str] = None,
) -> ProtagonistPick:
    """원화·발화·Story Bible에서 주인공을 선정합니다(LLM 없이 규칙 기반)."""
    hint = detect_explicit_protagonist(_text_source(speech, text))
    return _resolve(analyses, bible_characters, speech, child_age, hint)


async def choose_protagonist_async(
    analyses: Optional[list["ArtworkAnalysis"]],
    *,
    bible_characters: Optional[list[dict]] = None,
    speech: Optional["SpeechIntent"] = None,
    child_age: Optional[int] = None,
    router=None,
    db=None,
    text: Optional[str] = None,
) -> ProtagonistPick:
    """규칙 탐지 + LLM 보조까지 수행하는 비동기 주인공 선정."""
    src = _text_source(speech, text)
    hint = detect_explicit_protagonist(src)

    try:
        current_conf = float(hint.get("confidence") or 0.0) if isinstance(hint, dict) else 0.0
    except (TypeError, ValueError):
        current_conf = 0.0

    hint_name = hint.get("name") if isinstance(hint, dict) else None
    # 규칙이 이미 확실하거나(≥0.6) Bible 이름 매칭이 성립하면 LLM을 호출하지 않습니다
    bible_matched = _pick_from_bible(
        bible_characters, _gather_haystacks(analyses, speech)
    ) is not None or (
        bool(hint_name) and _find_bible_by_name(bible_characters, hint_name) is not None
    )

    if router is not None and src and not bible_matched and current_conf < 0.6:
        llm_hint = await infer_protagonist_from_text(db, router, src, child_age=child_age)
        if llm_hint:
            hint = llm_hint

    return _resolve(analyses, bible_characters, speech, child_age, hint)
