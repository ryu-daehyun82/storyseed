"""다색(multicolor) 캐릭터 지원 회귀 테스트.

무지개·알록달록한 사물처럼 여러 색을 지닌 캐릭터가 단일 색으로 고정되지 않아야 하고,
반대로 단일 색 캐릭터(핑핑=보라 등)는 기존 그대로 유지되어야 한다(거짓 양성 방지).
"""

import json
import types

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.context_builder import StoryContext
from app.engines.illustration import character_visual_prompt
from app.engines.image_understanding import ArtworkAnalysis
from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter
from app.engines.protagonist import (
    choose_protagonist,
    color_to_text,
    is_multicolor,
    personification_traits,
    resolve_character_color,
)
from app.engines.story_engine import StoryDraft
from app.engines.validator import (
    VALIDATOR_PROMPT,
    _is_multicolor_character,
    drop_multicolor_false_positives,
    validate_story,
)
from app.models import Base


def _art(labels_confs, colors=None, scene_guess=""):
    """(label, confidence) 튜플 목록으로 ArtworkAnalysis를 만듭니다."""
    return ArtworkAnalysis(
        objects=[{"label": l, "confidence": c} for l, c in labels_confs],
        colors=list(colors or []),
        scene_guess=scene_guess,
    )


MULTI_REF = {
    "character_id": "chr_0",
    "name": "알록이",
    "summary_for_llm": "",
    "immutable_traits": ["species=무지개", "color=무지개색", "multicolor=True"],
    "current_arc": None,
    "is_new_this_volume": False,
}

SINGLE_REF = {
    "character_id": "chr_1",
    "name": "핑핑",
    "summary_for_llm": "",
    "immutable_traits": ["species=공룡", "color=보라"],
    "current_arc": None,
    "is_new_this_volume": False,
}


@pytest.fixture
def db_session():
    """SQLite 인메모리 DB 세션을 제공합니다."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


class SequencedAdapter(LLMAdapter):
    name = "seq"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self._i = 0

    async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
        self.calls.append({"system": system, "user": user})
        idx = min(self._i, len(self.responses) - 1)
        self._i += 1
        return LLMResult(
            text=self.responses[idx], model="seq-model",
            tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0,
        )


def make_router(responses):
    """응답 목록으로 SequencedAdapter와 LLMRouter를 만듭니다."""
    adapter = SequencedAdapter(responses)
    return adapter, LLMRouter(adapters={"seq": adapter}, default="seq")


def make_ctx():
    """StoryContext를 MULTI_REF 캐릭터와 함께 생성합니다."""
    return StoryContext(
        child={"child_ref": "chd_test1234", "age_years": 5, "dev_stage": "A", "vocab_level": 2, "interests_tags": [], "locale": "ko"},
        artwork_analysis={"objects": [{"label": "무지개"}], "palette": ["빨강", "파랑"], "mood": "신남", "scene_hint": "하늘", "style_fingerprint": {}, "safety_flags": []},
        speech_intent={"transcript_cleaned": "무지개가 다리를 놔줬어", "confidence": 0.9, "intent": "상상 이야기", "key_elements": ["무지개"], "emotion": "기쁨"},
        parent_settings={"safety_level": "standard", "banned_topics": [], "education_tags": ["sharing"], "artwork_preserve_mode": "original_as_is", "language_style": None},
        story_bible_refs={"characters": [MULTI_REF], "world": None},
        series_context={"is_series": False, "series_id": None, "volume_number": 1, "previous_volume_summary": None, "unresolved_hooks": [], "recurring_motifs": []},
        creativity_knobs={"expansion_level": 2, "respect_rules": [], "humor_level": 1, "target_page_count": 12, "target_sentences_per_page": 2},
    )


def canned_story(pages: int = 12) -> dict:
    """테스트용 12쪽짜리 스토리 JSON을 생성합니다."""
    ONOMA = ["살금살금", "터덜터덜", "데굴데굴", "깡충깡충", "콩콩", "뒤뚱뒤뚱",
             "사뿐사뿐", "스르륵", "폴짝", "두리번두리번", "반짝반짝", "쿵쿵"]

    def _page_text(i: int) -> str:
        onoma = ONOMA[(i - 1) % len(ONOMA)]
        if i % 3 == 0:
            return (f"{i}번째 페이지에서 알록이는 {onoma} 하늘 길을 걸었어요. "
                    "햇빛이 구름 사이로 내려와 바닥에 그림자를 만들었어요. "
                    "알록이는 무지개 다리를 놓아 해님과 달님을 이어 주었어요.")
        return (f"{i}번째 페이지에서 알록이는 {onoma} 걸어 구름 앞에 섰어요. "
                "\"우와, 정말 멋지네!\" 알록이가 중얼거렸어요. "
                "알록이는 파란 빛과 노란 빛을 나란히 펼쳐 다리를 만들었어요.")

    return {
        "title": "알록이의 무지개 다리",
        "logline": "알록이가 해님과 달님을 이어 주는 이야기",
        "pages": [
            {"page_no": i, "text": _page_text(i), "narrative_beat": "ki",
             "illustration_note": {"characters": ["알록이"], "setting": "하늘", "action": "웃기",
                                   "expressions": {"알록이": "기쁨"}, "camera": "wide"},
             "emotion_tags": ["기쁨"], "child_quote_used": "무지개가 다리를 놔줬어" if i == 1 else None}
            for i in range(1, pages + 1)
        ],
        "characters_used": ["알록이"],
        "new_canon_candidates": [],
        "series_hook": None,
        "education_weave_note": "우정을 행동으로 표현",
    }


def clean_draft() -> StoryDraft:
    """canned_story에서 StoryDraft 객체를 생성합니다."""
    return StoryDraft.from_llm_json(canned_story())


# A. resolve_character_color 표 검증
@pytest.mark.parametrize(
    "label, colors, expected_result",
    [
        ("무지개", ["빨강", "파랑"], ("무지개색", ["빨강", "파랑"], True)),
        ("공룡", ["보라"], ("보라", [], False)),
        ("태양", ["노란색", "주황색"], ("노란색", [], False)),
        ("옷", ["빨강", "노랑", "파랑"], ("알록달록한 여러 색", ["빨강", "노랑", "파랑"], True)),
        ("나비", ["알록달록"], ("알록달록한 여러 색", [], True)),
        ("친구", None, ("알록달록한 색", [], False)),
        ("rainbow fish", ["red", "blue"], ("무지개색", ["red", "blue"], True)),
    ],
)
def test_resolve_character_color_table(label, colors, expected_result):
    """resolve_character_color의 다양한 입력 조합에 대한 표 검증을 수행합니다."""
    assert resolve_character_color(label, colors) == expected_result


# B. 다색 원화 → 다색 저장 (핵심)
def test_rainbow_artwork_becomes_multicolor():
    """무지개 원화 분석 결과가 다색 캐릭터로 저장되는지 검증합니다."""
    pick = choose_protagonist([_art([("무지개", 0.9), ("구름", 0.5)], colors=["빨강", "파랑"])])
    assert pick.immutable["color"] == "무지개색"
    assert pick.immutable["multicolor"] is True
    assert pick.immutable["palette"] == "빨강, 파랑"
    # 회귀 방지: 예전에는 colors[0]만 취해 "빨강" 단일색으로 굳었다.
    assert pick.immutable["color"] != "빨강"


# C. 단일색 캐릭터 회귀 방지 (가장 중요)
def test_single_color_character_stays_single():
    """단일색 캐릭터가 multicolor/palette 키 없이 유지되는지 검증합니다."""
    immutable = personification_traits("animal", "공룡", ["보라"])[0]
    assert immutable == {"species": "공룡", "color": "보라", "visual": "보라 공룡"}
    assert set(immutable.keys()) == {"species", "color", "visual"}
    assert "multicolor" not in immutable
    assert "palette" not in immutable


def test_two_colors_stay_single():
    """두 가지 색상이 주어져도 다색으로 처리되지 않는지 검증합니다."""
    immutable = personification_traits("nature", "태양", ["노란색", "주황색"])[0]
    assert immutable["color"] == "노란색"
    assert "multicolor" not in immutable
    assert "palette" not in immutable


def test_single_color_artwork_protagonist_unchanged():
    """단일색 원화가 choose_protagonist에서도 단일색으로 유지되는지 검증합니다."""
    pick = choose_protagonist([_art([("공룡", 0.9)], colors=["보라"])])
    assert pick.immutable["color"] == "보라"
    assert "multicolor" not in pick.immutable


# D. 다색 판정 규칙
def test_three_colors_is_multicolor():
    """색상 3개 이상이면 알록달록한 여러 색으로 처리되는지 검증합니다."""
    resolved_color, palette, is_multi = resolve_character_color("옷", ["빨강", "노랑", "파랑"])
    assert resolved_color == "알록달록한 여러 색"
    assert palette == ["빨강", "노랑", "파랑"]
    assert is_multi is True


def test_multicolor_token_in_colors():
    """colors에 알록달록 토큰이 있으면 다색으로 처리되는지 검증합니다."""
    resolved_color, palette, is_multi = resolve_character_color("나비", ["알록달록"])
    assert resolved_color == "알록달록한 여러 색"
    assert palette == []
    assert is_multi is True


def test_is_multicolor_legacy_string():
    """레거시 문자열 형태의 다색 판정을 검증합니다."""
    assert is_multicolor({"color": "알록달록한 색"}) is True
    assert is_multicolor({"color": "보라"}) is False
    assert is_multicolor({"color": "빨강", "multicolor": True}) is True


def test_color_to_text():
    """color_to_text의 다양한 입력 변환을 검증합니다."""
    assert color_to_text(["빨강", "파랑"]) == "빨강, 파랑"
    assert color_to_text("보라") == "보라"
    assert color_to_text(None) == ""


# E. validator — 다색 오판 제거
def test_is_multicolor_character_ref():
    """_is_multicolor_character가 다색/단일색 캐릭터 참조를 올바르게 판정하는지 검증합니다."""
    assert _is_multicolor_character(MULTI_REF) is True
    assert _is_multicolor_character(SINGLE_REF) is False
    assert _is_multicolor_character({}) is False
    assert _is_multicolor_character(None) is False


def test_drop_removes_multicolor_color_violation():
    """다색 캐릭터의 색상 위반이 올바르게 제거되는지 검증합니다."""
    violation = {
        "axis": "bible",
        "rule": "llm_judge",
        "severity": "major",
        "page_no": 2,
        "quote": "알록이는 무지개 다리의 빨간 부분을 담당하며",
        "reason": "알록이의 color=빨강 (immutable) 설정에 어긋남",
        "fix_suggestion": "단일 색으로 고정",
    }
    assert drop_multicolor_false_positives([violation], [MULTI_REF, SINGLE_REF]) == []


def test_drop_keeps_single_color_character_violation():
    """단일색 캐릭터의 색상 위반은 유지되어야 합니다."""
    violation = {
        "axis": "bible",
        "rule": "llm_judge",
        "severity": "major",
        "page_no": 2,
        "quote": "핑핑은 초록색 드레스를 입고",
        "reason": "핑핑의 color=보라 (immutable) 설정에 어긋남",
        "fix_suggestion": "보라색으로 되돌릴 것",
    }
    result = drop_multicolor_false_positives([violation], [MULTI_REF, SINGLE_REF])
    assert result == [violation]


def test_drop_keeps_non_bible_axes():
    """bible 축이 아닌 위반은 유지되어야 합니다."""
    violation = {
        "axis": "safety",
        "rule": "llm_judge",
        "severity": "major",
        "page_no": 2,
        "quote": "알록이는 무지개 다리의 빨간 부분을 담당하며",
        "reason": "알록이의 color=빨강 (immutable) 설정에 어긋남",
        "fix_suggestion": "단일 색으로 고정",
    }
    result = drop_multicolor_false_positives([violation], [MULTI_REF, SINGLE_REF])
    assert result == [violation]

    violation["axis"] = "narrative"
    result = drop_multicolor_false_positives([violation], [MULTI_REF, SINGLE_REF])
    assert result == [violation]


def test_drop_keeps_rule_based_violations():
    """규칙 기반 위반은 유지되어야 합니다."""
    violation = {
        "axis": "bible",
        "rule": "abstract_emotion_overuse",
        "severity": "major",
        "page_no": 2,
        "quote": "알록이는 무지개 다리의 빨간 부분을 담당하며",
        "reason": "알록이의 color=빨강 (immutable) 설정에 어긋남",
        "fix_suggestion": "단일 색으로 고정",
    }
    result = drop_multicolor_false_positives([violation], [MULTI_REF, SINGLE_REF])
    assert result == [violation]


def test_drop_keeps_non_color_bible_violation():
    """색상 단어가 없는 bible 위반은 유지되어야 합니다."""
    violation = {
        "axis": "bible",
        "rule": "llm_judge",
        "severity": "major",
        "page_no": 2,
        "quote": "알록이가 갑자기 사라졌어요",
        "reason": "알록이의 성격 설정에 어긋남",
        "fix_suggestion": "성격을 유지",
    }
    result = drop_multicolor_false_positives([violation], [MULTI_REF, SINGLE_REF])
    assert result == [violation]


def test_drop_handles_empty_inputs():
    """빈 입력에 대해 빈 결과를 반환하는지 검증합니다."""
    assert drop_multicolor_false_positives([], []) == []
    assert drop_multicolor_false_positives(None, None) == []


def test_validator_prompt_mentions_multicolor_exception():
    """validator 프롬프트에 다색 예외 문구가 포함되어 있는지 검증합니다."""
    assert "다색" in VALIDATOR_PROMPT
    assert "무지개색" in VALIDATOR_PROMPT


# F. validate_story 통합 (async)
@pytest.mark.asyncio
async def test_validate_story_ignores_multicolor_color_violation(db_session):
    """validate_story가 다색 캐릭터의 색 위반을 걸러내는지 통합 검증합니다."""
    judge_response = json.dumps({
        "verdict": "pass",
        "axis_scores": {"safety": 5, "age_fit": 5, "bible": 5, "narrative": 5},
        "violations": [{
            "axis": "bible",
            "page_no": 2,
            "severity": "major",
            "quote": "알록이는 무지개 다리의 빨간 부분을 담당하며",
            "reason": "알록이의 color=빨강 (immutable) 설정에 어긋남",
            "fix_suggestion": "단일 색으로 고정",
        }],
        "pass_threshold_note": "critical 0건 AND major ≤2건 AND 전 축 ≥3이면 pass",
    }, ensure_ascii=False)

    adapter, router = make_router([judge_response])
    report = await validate_story(db_session, router, clean_draft(), make_ctx(), grade="SS-3")

    assert not [v for v in report.violations if v.get("rule") == "llm_judge"]
    assert len(adapter.calls) == 1
    assert "다색 캐릭터 — 여러 색 묘사 허용" in adapter.calls[0]["system"]


# G. illustration 프롬프트
def test_character_visual_prompt_multicolor():
    """다색 캐릭터의 삽화 프롬프트에 색 목록이 포함되고 플래그는 빠지는지 검증합니다."""
    char = types.SimpleNamespace(canonical_desc={
        "immutable": {
            "species": "무지개",
            "color": "무지개색",
            "multicolor": True,
            "palette": "빨강, 파랑",
            "visual": "둥근 눈과 웃는 표정이 있는 의인화된 무지개",
            "personification": True,
        }
    })
    prompt = character_visual_prompt(char)
    assert "무지개색 무지개" in prompt
    assert "빨강, 파랑" in prompt
    assert "multicolor" not in prompt


def test_character_visual_prompt_single_color():
    """단일색 캐릭터의 삽화 프롬프트가 기존과 동일한지 검증합니다."""
    char = types.SimpleNamespace(canonical_desc={
        "immutable": {"species": "공룡", "color": "보라색"}
    })
    assert "보라색 공룡" in character_visual_prompt(char)
