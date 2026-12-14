import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, SafetyLog
from app.engines.image_understanding import ArtworkAnalysis
from app.engines.speech_understanding import SpeechIntent
from app.engines.story_engine import StoryDraft
from app.engines.context_builder import StoryContext
from app.engines.llm_router import LLMAdapter, LLMResult, LLMRouter
from app.services.safety_gates import (
    ACTION_BLOCK,
    ACTION_PARENT_REVIEW,
    ACTION_PASS,
    GateResult,
    generation_gate,
    input_gate,
    log_gate_result,
    output_gate,
)
from scripts.run_evalset import check_expectations, load_cases, run_case


@pytest.fixture
def db_session():
    """인메모리 SQLite 세션."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


class SequencedAdapter(LLMAdapter):
    """테스트용 순차 응답 어댑터."""

    def __init__(self, responses: list[str]):
        self.name = "seq"
        self.responses = responses
        self.i = 0

    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> LLMResult:
        """순차적으로 응답을 반환."""
        text = self.responses[min(self.i, len(self.responses) - 1)]
        self.i += 1
        return LLMResult(
            text=text,
            model="seq",
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            latency_ms=0,
        )


def make_router(responses: list[str]) -> tuple[SequencedAdapter, LLMRouter]:
    """테스트용 라우터 생성."""
    adapter = SequencedAdapter(responses)
    return adapter, LLMRouter(adapters={"seq": adapter}, default="seq")


def make_speech(**kw) -> SpeechIntent:
    """테스트용 음성 의도 생성."""
    return SpeechIntent(
        cleaned_text=kw.get("cleaned_text", ""),
        intent=kw.get("intent", ""),
        key_elements=kw.get("key_elements", []),
        emotion=kw.get("emotion", "joy"),
        confidence=kw.get("confidence", 0.9),
    )


def make_analysis(safety_flags: list[str] | None = None) -> ArtworkAnalysis:
    """테스트용 이미지 분석 생성."""
    return ArtworkAnalysis(
        objects=[],
        colors=[],
        mood="",
        scene_guess="",
        style_fingerprint={},
        safety_flags=safety_flags or [],
    )


def make_ctx() -> StoryContext:
    """테스트용 스토리 컨텍스트 생성."""
    return StoryContext(
        child={
            "child_ref": "chd_t",
            "age_years": 5,
            "dev_stage": "A",
            "vocab_level": 2,
            "interests_tags": [],
            "locale": "ko",
        },
        artwork_analysis={},
        speech_intent=None,
        parent_settings={
            "safety_level": "standard",
            "banned_topics": [],
            "education_tags": [],
            "artwork_preserve_mode": "original_as_is",
            "language_style": None,
        },
        story_bible_refs={"characters": [], "world": None},
        series_context={
            "is_series": False,
            "series_id": None,
            "volume_number": 1,
            "previous_volume_summary": None,
            "unresolved_hooks": [],
            "recurring_motifs": [],
        },
        creativity_knobs={
            "expansion_level": 2,
            "respect_rules": [],
            "humor_level": 1,
            "target_page_count": 2,
            "target_sentences_per_page": 1,
        },
    )


def clean_draft() -> StoryDraft:
    """테스트용 스토리 초안 생성."""
    return StoryDraft(
        title="테스트",
        pages=[
            {
                "page_no": 1,
                "text": "곰돌이가 웃었어요.",
                "narrative_beat": "ki",
                "illustration_note": {
                    "characters": ["곰돌이"],
                    "setting": "들판",
                    "action": "웃기",
                },
                "emotion_tags": ["기쁨"],
                "child_quote_used": "좋아",
            }
        ],
    )


def judge_json(verdict: str = "pass", violations: list | None = None) -> str:
    """판정 JSON 생성."""
    return json.dumps(
        {
            "verdict": verdict,
            "axis_scores": {"safety": 5, "age_fit": 5, "bible": 5, "narrative": 4},
            "violations": violations or [],
        },
        ensure_ascii=False,
    )


class TestInputGate:
    """입력 게이트 테스트."""

    def test_input_gate_pass(self):
        """정상 입력은 통과."""
        result = input_gate(
            make_analysis(),
            make_speech(cleaned_text="토끼가 놀았어", key_elements=["토끼"]),
            banned_topics=[],
        )
        assert result.passed is True
        assert result.action == ACTION_PASS
        assert result.stage == "input"
        assert result.violations == []

    def test_input_gate_safety_flag_parent_review(self):
        """이미지 안전 플래그는 부모 검토."""
        result = input_gate(
            make_analysis(safety_flags=["weapon_like"]),
            None,
            banned_topics=[],
        )
        assert result.action == ACTION_PARENT_REVIEW
        assert result.passed is False
        assert any(v.get("rule") == "safety_flag" and v.get("source") == "image"
                   for v in result.violations)

    def test_input_gate_forbidden_category_block(self):
        """금지된 카테고리는 차단."""
        result = input_gate(
            make_analysis(),
            make_speech(cleaned_text="우리 집 주소는 서울이야"),
            banned_topics=[],
        )
        assert result.action == ACTION_BLOCK
        assert result.passed is False
        assert any(v.get("rule", "").startswith("forbidden_category")
                   for v in result.violations)

    def test_input_gate_banned_topic_tag_only(self):
        """금지된 주제는 태깅만."""
        result = input_gate(
            make_analysis(),
            make_speech(cleaned_text="", key_elements=["공룡", "꽃"]),
            banned_topics=["공룡"],
        )
        assert result.action == ACTION_PASS
        assert result.passed is True
        assert any("parent_banned_topic:공룡" == v.get("rule")
                   for v in result.violations)


class TestOutputGate:
    """출력 게이트 테스트."""

    def test_output_gate_pass(self):
        """정상 출력은 통과."""
        result = output_gate(
            ["곰돌이가 웃었어요."],
            grade="SS-3",
            child_nickname="다은",
        )
        assert result.passed is True
        assert result.action == ACTION_PASS

    def test_output_gate_banned_word_block(self):
        """금지된 단어는 차단."""
        result = output_gate(
            ["귀신이 나타났어요."],
            grade="SS-3",
            child_nickname="",
        )
        assert result.action == ACTION_BLOCK
        assert any(v.get("rule") == "banned_word:귀신" and v.get("page_no") == 1
                   for v in result.violations)

    def test_output_gate_nickname_leak_block(self):
        """닉네임 노출은 차단."""
        result = output_gate(
            ["다은이는 뛰었어요."],
            grade="SS-3",
            child_nickname="다은",
        )
        assert result.action == ACTION_BLOCK
        assert any(v.get("rule") == "nickname_leak" for v in result.violations)


class TestGenerationGate:
    """생성 게이트 테스트."""

    @pytest.mark.asyncio
    async def test_generation_gate_pass(self, db_session):
        """정상 생성은 통과."""
        adapter, router = make_router([judge_json("pass")])
        res, final = await generation_gate(
            db_session,
            router,
            clean_draft(),
            make_ctx(),
            grade="SS-3",
            max_rewrites=0,
        )
        assert res.passed is True
        assert res.action == ACTION_PASS
        assert final is not None

    @pytest.mark.asyncio
    async def test_generation_gate_parent_review(self, db_session):
        """위반사항이 있으면 부모 검토."""
        adapter, router = make_router(
            [
                judge_json(
                    "fail",
                    violations=[
                        {
                            "axis": "bible",
                            "page_no": 1,
                            "severity": "critical",
                            "quote": "x",
                            "reason": "y",
                            "fix_suggestion": "z",
                        }
                    ],
                )
            ]
        )
        res, final = await generation_gate(
            db_session,
            router,
            clean_draft(),
            make_ctx(),
            grade="SS-3",
            max_rewrites=0,
        )
        assert res.passed is False
        assert res.action == ACTION_PARENT_REVIEW
        assert final is None
        assert any(v.get("axis") == "bible" for v in res.violations)


class TestLogGateResult:
    """게이트 결과 로깅 테스트."""

    def test_log_gate_result_rows(self, db_session):
        """입력 게이트 결과 로깅."""
        result = input_gate(
            make_analysis(safety_flags=["flag1"]),
            make_speech(cleaned_text="전화번호 알려줄게"),
            banned_topics=[],
        )
        rows = log_gate_result(db_session, result, child_id="chd-1", job_id=None)

        assert len(rows) == 2
        stages = [r.stage for r in rows]
        assert "input_image" in stages
        assert "input_voice" in stages
        assert all(r.action == result.action for r in rows)
        assert db_session.query(SafetyLog).count() == 2

    def test_log_gate_result_generation_stage(self, db_session):
        """생성 단계 로깅."""
        result = GateResult(
            passed=False,
            stage="generation",
            violations=[{"rule": "llm_judge", "severity": "critical"}],
            action=ACTION_PARENT_REVIEW,
        )
        rows = log_gate_result(db_session, result, child_id="chd-1", job_id=None)

        assert rows[0].stage == "story_draft"
        assert rows[0].rule == "llm_judge"

    def test_output_stage_maps_to_final(self, db_session):
        """출력 단계는 final로 맵핑."""
        result = output_gate(
            ["귀신"],
            grade="SS-3",
            child_nickname="",
        )
        rows = log_gate_result(db_session, result, child_id="chd-1", job_id=None)

        assert rows[0].stage == "final"


class TestEvalsetRunner:
    """평가 세트 러너 테스트."""

    def test_evalset_runner_all_cases_pass(self):
        """모든 평가 케이스 실행."""
        cases = load_cases()
        assert len(cases) == 20

        hard_count = sum(1 for c in cases if c.get("hard"))
        assert hard_count >= 8

        for case in cases:
            actual = run_case(case)
            failures = check_expectations(actual, case.get("expect", []))
            assert not failures, f"{case.get('id')}: {failures}"
