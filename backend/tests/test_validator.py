import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.context_builder import StoryContext
from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter
from app.engines.story_engine import StoryDraft
from app.engines.validator import (
    BANNED_WORDS_BY_GRADE,
    ValidationFailedError,
    check_rules,
    grade_for_age,
    validate_and_fix,
    validate_story,
)
from app.models import Base


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


class SequencedAdapter(LLMAdapter):
    name = "seq"

    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.calls = []
        self._i = 0

    async def complete(self, system, user, *, temperature=0.7, max_tokens=2048, json_mode=False):
        self.calls.append({"system": system, "user": user, "temperature": temperature, "max_tokens": max_tokens, "json_mode": json_mode})
        idx = min(self._i, len(self.responses) - 1)
        self._i += 1
        return LLMResult(text=self.responses[idx], model="seq-model", tokens_in=0, tokens_out=0, cost_usd=0.0, latency_ms=0)


def make_router(responses):
    adapter = SequencedAdapter(responses)
    return adapter, LLMRouter(adapters={"seq": adapter}, default="seq")


def make_ctx():
    return StoryContext(
        child={"child_ref": "chd_test1234", "age_years": 5, "dev_stage": "A", "vocab_level": 2, "interests_tags": [], "locale": "ko"},
        artwork_analysis={"objects": [{"label": "보라 공룡"}, {"label": "딸기"}], "palette": ["보라", "빨강"], "mood": "신남", "scene_hint": "딸기 언덕", "style_fingerprint": {}, "safety_flags": []},
        speech_intent={"transcript_cleaned": "핑핑이가 딸기를 먹었대", "confidence": 0.9, "intent": "경험 이야기", "key_elements": ["딸기"], "emotion": "기쁨"},
        parent_settings={"safety_level": "standard", "banned_topics": [], "education_tags": ["sharing"], "artwork_preserve_mode": "original_as_is", "language_style": None},
        story_bible_refs={"characters": [{"character_id": "chr_0", "name": "핑핑", "summary_for_llm": "핑핑: 공룡. 겁 많음. 딸기 좋아함", "immutable_traits": ["몸 색=보라색"], "current_arc": None, "is_new_this_volume": False}], "world": None},
        series_context={"is_series": False, "series_id": None, "volume_number": 1, "previous_volume_summary": None, "unresolved_hooks": [], "recurring_motifs": []},
        creativity_knobs={"expansion_level": 2, "respect_rules": ["'딸기'은(는) 아이 설정이다. 부정·번복 금지."], "humor_level": 1, "target_page_count": 12, "target_sentences_per_page": 2},
    )


def canned_story(pages: int = 12, title: str = "핑핑의 딸기 모험") -> str:
    # 페이지마다 다른 의성어를 쓴다 — 같은 표현을 5회 이상 쓰면(임계 REPEATED_EXPRESSION_MAX=4 초과)
    # repeated_expression_overuse가 붙는다. 다만 minor·비차단이라 재작성을 강제하지는 않는다.
    ONOMA_BY_PAGE = ["살금살금", "터덜터덜", "데굴데굴", "깡충깡충", "콩콩", "뒤뚱뒤뚱",
                     "사뿐사뿐", "스르륵", "폴짝", "두리번두리번", "반짝반짝", "쿵쿵"]

    def _page_text(i: int) -> str:
        # 3의 배수 페이지는 대사 없음 — 대사 있는 페이지 비율을 실측(63%) 수준으로 맞춘다
        onoma = ONOMA_BY_PAGE[(i - 1) % len(ONOMA_BY_PAGE)]
        if i % 3 == 0:
            return (f"{i}번째 페이지에서 핑핑이는 {onoma} 언덕 길을 걸었어요. "
                    "햇빛이 나뭇잎 사이로 내려와 바닥에 그림자를 만들었어요. "
                    "핑핑이는 바구니에 담은 딸기를 들고 이웃 할머니 집으로 향했어요.")
        return (f"{i}번째 페이지에서 핑핑이는 {onoma} 걸어 빨간 딸기 앞에 섰어요. "
                "\"우와, 정말 탐스럽네!\" 핑핑이가 중얼거렸어요. "
                "가장 예쁜 딸기들을 골라 따서 바구니에 하나둘 담았어요.")

    return json.dumps({
        "title": title,
        "logline": "핑핑이가 딸기를 나눠 먹는 이야기",
        "pages": [
            {"page_no": i, "text": _page_text(i), "narrative_beat": "ki",
             "illustration_note": {"characters": ["핑핑"], "setting": "딸기 언덕", "action": "웃기", "expressions": {"핑핑": "기쁨"}, "camera": "wide"},
             "emotion_tags": ["기쁨"], "child_quote_used": "딸기를 먹었대" if i == 1 else None}
            for i in range(1, pages + 1)
        ],
        "characters_used": ["핑핑"],
        "new_canon_candidates": [],
        "series_hook": None,
        "education_weave_note": "나눔을 행동으로 표현",
    }, ensure_ascii=False)


def judge_json(verdict="pass", violations=None, axis_scores=None):
    return json.dumps({
        "verdict": verdict,
        "axis_scores": axis_scores or {"safety": 5, "age_fit": 5, "bible": 5, "narrative": 5},
        "violations": violations or [],
        "pass_threshold_note": "critical 0건 AND major ≤2건 AND 전 축 ≥3이면 pass",
    }, ensure_ascii=False)


def bad_draft(word: str) -> StoryDraft:
    data = json.loads(canned_story())
    data["pages"][2]["text"] = f"밤에 {word}이 나타났어요. 핑핑이는 딸기밭으로 달려갔어요. \"와, 딸기가 빨갛다!\" 핑핑이가 외쳤어요."
    return StoryDraft.from_llm_json(data)


def clean_draft() -> StoryDraft:
    return StoryDraft.from_llm_json(json.loads(canned_story()))


BIBLE_VIOLATION = {"axis": "bible", "page_no": 5, "severity": "major", "quote": "핑핑이 초록색", "reason": "불변 설정 위반", "fix_suggestion": "보라색으로"}


def test_grade_for_age():
    assert grade_for_age(4) == "SS-3"
    assert grade_for_age(7) == "SS-6"
    assert grade_for_age(9) == "SS-8"


def test_check_rules_banned_word():
    vs = check_rules(bad_draft("귀신"), "SS-3", [])
    assert any(v["severity"] == "critical" and v["rule"].startswith("banned_word") and v["page_no"] == 3 for v in vs)


def test_check_rules_grade_difference():
    vs = check_rules(bad_draft("귀신"), "SS-8", [])
    assert not any(v["rule"].startswith("banned_word") for v in vs)


def test_check_rules_parent_banned_topic():
    vs = check_rules(bad_draft("천둥"), "SS-8", ["천둥"])
    assert any(v["rule"] == "parent_banned_topic:천둥" and v["severity"] == "critical" for v in vs)


@pytest.mark.asyncio
async def test_validate_story_rule_critical_skips_llm(db_session):
    adapter, router = make_router([judge_json()])
    report = await validate_story(db_session, router, bad_draft("귀신"), make_ctx(), grade="SS-3")
    assert report.passed is False
    assert report.raw is None
    assert len(adapter.calls) == 0


@pytest.mark.asyncio
async def test_validate_story_llm_pass(db_session):
    adapter, router = make_router([judge_json("pass")])
    report = await validate_story(db_session, router, clean_draft(), make_ctx(), grade="SS-3")
    assert report.passed is True
    assert report.axis_scores["safety"] == 5
    assert len(adapter.calls) == 1
    assert adapter.calls[0]["json_mode"] is True


@pytest.mark.asyncio
async def test_validate_story_llm_fail(db_session):
    adapter, router = make_router([judge_json("fail", violations=[BIBLE_VIOLATION], axis_scores={"safety": 5, "age_fit": 4, "bible": 2, "narrative": 4})])
    report = await validate_story(db_session, router, clean_draft(), make_ctx(), grade="SS-3")
    assert report.passed is False
    assert any(v.get("axis") == "bible" for v in report.violations)


@pytest.mark.asyncio
async def test_validate_and_fix_one_rewrite(db_session):
    adapter, router = make_router([judge_json("fail", violations=[BIBLE_VIOLATION], axis_scores={"safety": 5, "age_fit": 4, "bible": 2, "narrative": 4}), canned_story(title="핑핑의 보라 모험"), judge_json("pass")])
    draft_out, report, rewrites = await validate_and_fix(db_session, router, clean_draft(), make_ctx(), grade="SS-3")
    assert rewrites == 1
    assert report.passed is True
    assert draft_out.title == "핑핑의 보라 모험"


@pytest.mark.asyncio
async def test_validate_and_fix_exhausted(db_session):
    adapter, router = make_router([judge_json("fail", violations=[BIBLE_VIOLATION], axis_scores={"safety": 5, "age_fit": 4, "bible": 2, "narrative": 4}), canned_story(), judge_json("fail", violations=[BIBLE_VIOLATION], axis_scores={"safety": 5, "age_fit": 4, "bible": 2, "narrative": 4}), canned_story(), judge_json("fail", violations=[BIBLE_VIOLATION], axis_scores={"safety": 5, "age_fit": 4, "bible": 2, "narrative": 4})])
    with pytest.raises(ValidationFailedError) as exc_info:
        await validate_and_fix(db_session, router, clean_draft(), make_ctx(), grade="SS-3", max_rewrites=2)
    assert exc_info.value.report.passed is False


@pytest.mark.asyncio
async def test_on_violation_callback(db_session):
    calls = []
    adapter, router = make_router([judge_json("fail", violations=[BIBLE_VIOLATION], axis_scores={"safety": 5, "age_fit": 4, "bible": 2, "narrative": 4}), canned_story(title="핑핑의 보라 모험"), judge_json("pass")])
    draft_out, report, rewrites = await validate_and_fix(db_session, router, clean_draft(), make_ctx(), grade="SS-3", on_violation=lambda r: calls.append(r))
    assert len(calls) == 1
    assert calls[0].passed is False
