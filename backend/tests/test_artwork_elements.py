"""원화(아이 그림) 요소가 본문에 반드시 등장하도록 강제하는 선정·프롬프트·검증 로직 테스트."""
import types

import pytest

from app.engines.context_builder import (
    StoryContext,
    merge_artwork_analyses,
    select_must_include,
    summarize_for_prompt,
)
from app.engines.validator import (
    BLOCKING_NARRATIVE_RULES,
    artwork_element_present,
    check_rules,
)


def make_ctx(must_include, common_elements=None, artwork_analysis=None):
    """테스트용 StoryContext 생성."""
    if common_elements is None:
        common_elements = {
            "source_count": 0,
            "all_objects": [],
            "repeated_objects": [],
            "repeated_colors": [],
            "mood_summary": {},
            "conflicts": [],
            "style_fingerprint": {},
        }
    if artwork_analysis is None:
        artwork_analysis = {"objects": [], "mood": "", "scene_hint": ""}
    return StoryContext(
        child={"age_years": 5, "dev_stage": "전조작기", "vocab_level": "초급"},
        must_include=must_include,
        common_elements=common_elements,
        artwork_analysis=artwork_analysis,
    )


def make_draft(pages_text, elements_used=None):
    """check_rules가 요구하는 최소 필드만 가진 초안 더미."""
    return types.SimpleNamespace(
        title="테스트",
        pages=[{"page_no": i + 1, "text": t} for i, t in enumerate(pages_text)],
        elements_used=list(elements_used or []),
        refrain="",
        hook="",
        summary="",
    )


def get_missing_violations(violations):
    """missing_artwork_elements 규칙 위반만 추출한다(다른 규칙은 함께 나올 수 있다)."""
    return [v for v in violations if v.get("rule") == "missing_artwork_elements"]


THREE_ARTWORK_OBJECTS = [
    {"label": "태양", "confidence": 0.9, "appears_in": 1, "source_indices": [0]},
    {"label": "달", "confidence": 0.9, "appears_in": 1, "source_indices": [1]},
    {"label": "무지개", "confidence": 0.9, "appears_in": 1, "source_indices": [2]},
    {"label": "모자", "confidence": 0.8, "appears_in": 1, "source_indices": [1]},
    {"label": "구름", "confidence": 0.8, "appears_in": 1, "source_indices": [2]},
    {"label": "햇살", "confidence": 0.6, "appears_in": 1, "source_indices": [2]},
]

SIX_PAGES_NO_HAT = [
    "달님이 하늘에서 웃고 있었어요. 별들이 반짝였어요.",
    "아이가 창가에서 바라보았어요. 바람이 살랑 불었어요.",
    "구름이 천천히 지나갔어요. 밤이 조용했어요.",
    "달이 높이 떠 있었어요. 아이는 스르르 잠이 들었어요.",
    "아침이 되자 해가 떠올랐어요. 새들이 노래했어요.",
    "아이는 일어나 창밖을 보았어요. 참 좋은 하루였어요.",
]


def test_그림_3장_자리_충분하면_전부_포함():
    """자리가 충분하면 세 그림의 요소가 하나도 빠지지 않는다."""
    result = select_must_include(THREE_ARTWORK_OBJECTS, max_count=8, source_count=3)
    assert set(result) == {"태양", "달", "무지개", "모자", "구름", "햇살"}


def test_그림_3장_자리_부족해도_각_그림_최소1개():
    """자리가 부족해도 각 그림에서 최소 1개씩은 반드시 확보된다."""
    result = select_must_include(THREE_ARTWORK_OBJECTS, max_count=3, source_count=3)
    assert result == ["태양", "달", "무지개"]
    assert "달" in result  # 두 번째 그림(index=1)의 요소가 통째로 빠지면 안 된다


def test_한_그림의_요소가_통째로_빠지지_않음():
    """한 그림이 높은 confidence로 자리를 독식해도 다른 그림의 요소가 살아남는다(핵심 회귀 방지)."""
    objs = [
        {"label": f"그림0요소{i}", "confidence": 0.95, "appears_in": 1, "source_indices": [0]}
        for i in range(5)
    ]
    for src in (1, 2, 3):
        objs.append(
            {"label": f"그림{src}요소", "confidence": 0.5, "appears_in": 1, "source_indices": [src]}
        )

    result = select_must_include(objs, max_count=5, source_count=4)
    assert len(result) == 5
    for src in (1, 2, 3):
        assert f"그림{src}요소" in result

    # 옛 방식(전체를 confidence로 줄세워 상위 N개)이었다면 그림1~3이 전멸했다
    legacy = [obj["label"] for obj in objs[:5]]
    assert not any(f"그림{src}요소" in legacy for src in (1, 2, 3))


def test_merge_artwork_analyses_출처_그림_인덱스_노출():
    """병합 결과의 각 객체가 어느 그림에서 왔는지 source_indices로 드러난다."""
    analyses = [
        types.SimpleNamespace(
            objects=[{"label": "달", "confidence": 0.9}],
            colors=[], mood="", scene_guess="", style_fingerprint={},
        ),
        types.SimpleNamespace(
            objects=[{"label": "달", "confidence": 0.8}, {"label": "모자", "confidence": 0.8}],
            colors=[], mood="", scene_guess="", style_fingerprint={},
        ),
    ]
    result = merge_artwork_analyses(analyses)
    by_label = {o["label"]: o for o in result["all_objects"]}
    assert by_label["달"]["source_indices"] == [0, 1]
    assert by_label["모자"]["source_indices"] == [1]


def test_프롬프트에_지시블록과_출처표기가_들어간다():
    """한 줄 나열 대신 출처·구체장면·자기점검 지시가 블록으로 프롬프트에 들어간다."""
    ctx = make_ctx(
        must_include=["달", "모자"],
        common_elements={
            "source_count": 2,
            "all_objects": [
                {"label": "달", "confidence": 0.9, "appears_in": 1, "source_indices": [1]},
                {"label": "모자", "confidence": 0.8, "appears_in": 1, "source_indices": [1]},
            ],
            "repeated_objects": [], "repeated_colors": [], "mood_summary": {}, "conflicts": [],
        },
    )
    result = summarize_for_prompt(ctx)
    assert "[아이가 그린 것 — 반드시 본문에 등장]" in result
    assert "2) 모자 (그림2)" in result
    assert "0쪽인 요소가 있으면" in result
    assert "배경 설명으로 한 번 스치는 것은 등장으로 치지 않습니다" in result


def test_그림_1장이어도_지시블록이_나간다():
    """그림이 1장일 때도 필수 등장 지시가 프롬프트에 들어간다(예전에는 2장 이상에서만 나갔다)."""
    ctx = make_ctx(
        must_include=["달"],
        common_elements={
            "source_count": 1,
            "all_objects": [
                {"label": "달", "confidence": 0.9, "appears_in": 1, "source_indices": [0]},
            ],
            "repeated_objects": [], "repeated_colors": [], "mood_summary": {}, "conflicts": [],
        },
        artwork_analysis={"objects": [{"label": "달"}], "mood": "밝음", "scene_hint": "밤하늘"},
    )
    result = summarize_for_prompt(ctx)
    assert "[아이가 그린 것 — 반드시 본문에 등장]" in result
    assert "1) 달 (그림1)" in result


def test_복합어는_핵심명사만_나와도_등장으로_인정():
    """의도: must_include가 '마법사 모자'인데 본문이 '모자'라고만 써도 아이가 그린 사물이
    실제로 이야기에 나온 것이므로 등장으로 인정한다(누락 오판 방지)."""
    assert artwork_element_present("마법사 모자", "달님이 모자를 쓰고 웃었어요.") is True


def test_복합어라도_아예_없으면_누락():
    """핵심 명사조차 본문에 없으면 등장으로 인정하지 않는다."""
    assert artwork_element_present("마법사 모자", "달님이 하늘에서 웃었어요.") is False


def test_공백없는_낱말은_부분일치_금지():
    """의도: 부분 일치를 넓히면 실제 누락을 놓친다. '무지'는 '무지개'가 아니다."""
    assert artwork_element_present("무지개", "무지 좋은 날이었어요.") is False


def test_빈_입력은_등장아님():
    """빈 요소나 빈 본문은 등장으로 치지 않는다."""
    assert artwork_element_present("모자", "") is False
    assert artwork_element_present("", "모자") is False


def test_실제_누락은_반드시_잡힌다():
    """느슨해지지 않았다는 증명 — 요소가 본문에 아예 없으면 major 위반으로 검출된다."""
    draft = make_draft(SIX_PAGES_NO_HAT)
    violations = check_rules(draft, "A", [], must_include=["달", "모자"])
    missing = get_missing_violations(violations)
    assert len(missing) == 1
    assert missing[0]["missing_elements"] == ["모자"]
    assert missing[0]["severity"] == "major"


def test_자기신고로는_우회할_수_없다():
    """LLM이 elements_used에 '썼다'고 신고해도 본문에 없으면 통과시키지 않는다."""
    draft = make_draft(SIX_PAGES_NO_HAT, elements_used=["달", "모자"])
    violations = check_rules(draft, "A", [], must_include=["달", "모자"])
    missing = get_missing_violations(violations)
    assert len(missing) == 1
    assert "자기신고 불일치" in missing[0]["detail"]


def test_모두_등장하면_위반없음():
    """필수 요소가 모두 본문에 나오면 원화 요소 위반은 없다."""
    draft = make_draft([
        "달님이 모자를 쓰고 하늘에서 웃었어요.",
        "아이가 달을 바라보았어요. 참 신기했어요.",
    ])
    violations = check_rules(draft, "A", [], must_include=["달", "모자"])
    assert get_missing_violations(violations) == []


def test_별칭맵_캐릭터_species에서_생성():
    """캐릭터 immutable_traits의 species=값을 키로, 캐릭터 이름을 별칭으로 매핑한다."""
    from app.engines.validator import build_artwork_element_aliases
    ctx = types.SimpleNamespace(
        story_bible_refs={"characters": [
            {"name": "햇살이", "immutable_traits": ["species=태양", "color=노란색"]},
            {"name": "알록이", "immutable_traits": ["species=무지개"]},
        ]},
        protagonist=None,
    )
    assert build_artwork_element_aliases(ctx) == {"태양": ["햇살이"], "무지개": ["알록이"]}


def test_별칭맵_주인공에서도_생성():
    """주인공의 label/species를 키로, 지어진 이름을 별칭으로 등록한다(중복 없이)."""
    from app.engines.validator import build_artwork_element_aliases
    ctx = types.SimpleNamespace(
        story_bible_refs={},
        protagonist={"label": "달", "suggested_name": "달님이", "immutable": {"species": "달"}},
    )
    assert build_artwork_element_aliases(ctx)["달"] == ["달님이"]


def test_별칭맵_이상입력에도_예외없음():
    """망가진 컨텍스트가 와도 검증이 죽으면 안 된다 — 항상 dict를 반환한다."""
    from app.engines.validator import build_artwork_element_aliases
    cases = [
        types.SimpleNamespace(),
        types.SimpleNamespace(story_bible_refs=None, protagonist=None),
        types.SimpleNamespace(story_bible_refs={"characters": "문자열"}, protagonist=[1, 2]),
        types.SimpleNamespace(
            story_bible_refs={"characters": [None, 42, {"name": "", "immutable_traits": ["species=x"]}]},
            protagonist={"suggested_name": None, "immutable": None},
        ),
    ]
    for ctx in cases:
        assert isinstance(build_artwork_element_aliases(ctx), dict)


def test_의인화된_요소는_별칭으로_등장인정():
    """아이가 그린 '태양'이 캐릭터 '햇살이'로 의인화돼 이야기 내내 나오면 등장으로 인정한다 —
    그 그림은 실제로 쓰였으므로 누락이 아니다."""
    draft = make_draft([
        "햇살이는 하늘 위에서 환하게 웃었어요.",
        "햇살이와 달님은 무지개 위에서 손을 잡았어요.",
    ])
    violations = check_rules(draft, "A", [], must_include=["태양"], element_aliases={"태양": ["햇살이"]})
    assert get_missing_violations(violations) == []


def test_별칭이_있어도_본문에_없으면_누락():
    """느슨해지지 않았다는 증명 — 별칭조차 본문에 없으면 그 요소는 여전히 누락으로 잡힌다."""
    draft = make_draft([
        "햇살이는 하늘 위에서 환하게 웃었어요.",
        "햇살이와 달님은 무지개 위에서 손을 잡았어요.",
    ])
    violations = check_rules(
        draft, "A", [],
        must_include=["태양", "모자"],
        element_aliases={"태양": ["햇살이"], "모자": ["모자장수"]},
    )
    missing = get_missing_violations(violations)
    assert len(missing) == 1
    assert missing[0]["missing_elements"] == ["모자"]


def test_별칭맵_없으면_기존동작():
    """element_aliases가 없으면 하위호환 — 요소 문자열 자체로만 판정한다."""
    draft = make_draft(["햇살이는 하늘 위에서 환하게 웃었어요."])
    violations = check_rules(draft, "A", [], must_include=["태양"], element_aliases=None)
    missing = get_missing_violations(violations)
    assert len(missing) == 1
    assert missing[0]["missing_elements"] == ["태양"]


def test_원화요소_누락은_차단규칙이다():
    """아이 그림이 안 나온 책은 실패작이므로 재작성을 강제한다."""
    assert "missing_artwork_elements" in BLOCKING_NARRATIVE_RULES
