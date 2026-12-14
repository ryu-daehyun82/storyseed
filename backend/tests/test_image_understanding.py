import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.image_understanding import (
    DEFAULT_ANALYZE_TEMPLATE,
    ENGINE_NAME,
    PROMPT_NAME,
    EVALUATIVE_TERMS,
    ImageUnderstandingError,
    EvaluationLeakError,
    ArtworkAnalysis,
    ensure_prompt,
    assert_no_evaluation,
    understand_artwork,
    style_fingerprint_to_prompt,
)
from app.engines.llm_router import LLMResult
from app.models import Base
from app.models.ops import PromptVersion


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    session = SessionLocal()
    yield session
    session.close()


def make_result(text):
    return LLMResult(
        text=text,
        model="fake-vision",
        tokens_in=10,
        tokens_out=20,
        cost_usd=0.0,
        latency_ms=5,
    )


def make_fake_vision(responses):
    calls = []

    async def fake_vision(image_bytes, system, model="gpt-4o"):
        calls.append({"image_bytes": image_bytes, "system": system})
        text = responses[min(len(calls) - 1, len(responses) - 1)]
        return make_result(text)

    return fake_vision, calls


GOOD_JSON = json.dumps(
    {
        "objects": [
            {"label": "고양이", "confidence": 0.7},
            {"label": "구름", "confidence": 0.4},
        ],
        "colors": ["보라", "초록"],
        "mood": "신나는",
        "scene_guess": "고양이가 들판에서 노는 장면",
        "style_fingerprint": {
            "line_weight": "thick",
            "coloring_style": "crayon",
            "fill_pattern": "outline",
            "palette": ["#aa66cc", "초록"],
        },
        "safety_flags": [],
    },
    ensure_ascii=False,
)


@pytest.mark.asyncio
async def test_understand_artwork_happy_path(db_session):
    fake_vision, calls = make_fake_vision([GOOD_JSON])
    analysis, result = await understand_artwork(
        db_session, b"png-bytes", vision_call=fake_vision
    )

    assert analysis.objects[0]["label"] == "고양이"
    assert analysis.objects[0]["confidence"] == 0.7
    assert analysis.colors == ["보라", "초록"]
    assert analysis.mood == "신나는"
    assert len(analysis.scene_guess) > 0
    assert analysis.style_fingerprint["line_weight"] == "thick"
    assert analysis.safety_flags == []
    assert result.model == "fake-vision"
    assert len(calls) == 1
    assert calls[0]["image_bytes"] == b"png-bytes"
    assert "JSON" in calls[0]["system"]


@pytest.mark.asyncio
async def test_evaluative_mood_raises(db_session):
    evaluative_json = json.dumps(
        {
            "objects": [],
            "colors": [],
            "mood": "잘 그렸어요",
            "scene_guess": "",
            "style_fingerprint": {},
            "safety_flags": [],
        },
        ensure_ascii=False,
    )
    fake_vision, _ = make_fake_vision([evaluative_json])

    with pytest.raises(EvaluationLeakError):
        await understand_artwork(db_session, b"png-bytes", vision_call=fake_vision)


@pytest.mark.asyncio
async def test_retry_then_success(db_session):
    fake_vision, calls = make_fake_vision(["{broken", GOOD_JSON])

    analysis, result = await understand_artwork(
        db_session, b"png-bytes", vision_call=fake_vision
    )

    assert len(calls) == 2
    assert analysis.mood == "신나는"


@pytest.mark.asyncio
async def test_always_broken_raises(db_session):
    fake_vision, calls = make_fake_vision(["not json"])

    with pytest.raises(ImageUnderstandingError):
        await understand_artwork(db_session, b"png-bytes", vision_call=fake_vision)

    assert len(calls) == 2


def test_ensure_prompt_idempotent(db_session):
    pv1 = ensure_prompt(db_session)
    pv2 = ensure_prompt(db_session)

    assert pv1.id == pv2.id
    assert pv1.is_active is True

    count = db_session.query(PromptVersion).filter(
        PromptVersion.engine == ENGINE_NAME, PromptVersion.name == PROMPT_NAME
    ).count()
    assert count == 1


def test_assert_no_evaluation_pass_and_fail():
    clean_dict = {"objects": [], "colors": [], "mood": "happy"}
    assert_no_evaluation(clean_dict)

    evaluative_dict = {"scene_guess": "아이가 서툴게 그린 집"}
    with pytest.raises(EvaluationLeakError):
        assert_no_evaluation(evaluative_dict)


def test_style_fingerprint_to_prompt_thick_crayon():
    fp = {
        "line_weight": "thick",
        "coloring_style": "crayon",
        "fill_pattern": "outline",
        "palette": ["보라", "초록"],
    }
    result = style_fingerprint_to_prompt(fp)

    assert "굵고 자신있는 선" in result
    assert "크레용 질감" in result
    assert "윤곽선 위주" in result
    assert "보라" in result


def test_style_fingerprint_to_prompt_unknown_ignored():
    fp = {"line_weight": "laser", "coloring_style": "pencil"}
    result = style_fingerprint_to_prompt(fp)
    assert "색연필" in result
    assert "laser" not in result
    assert result != ""
    assert style_fingerprint_to_prompt({}) == ""
