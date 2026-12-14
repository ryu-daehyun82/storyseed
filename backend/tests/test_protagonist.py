import json

import pytest

from app.engines.image_understanding import ArtworkAnalysis
from app.engines.llm_router import LLMRouter, MockAdapter
from app.engines.speech_understanding import SpeechIntent
from app.engines.protagonist import (
    CATEGORY_PRIORITY,
    NAME_SUGGESTIONS,
    ProtagonistPick,
    build_virtual_protagonist,
    choose_protagonist,
    choose_protagonist_async,
    classify_label,
    detect_explicit_protagonist,
    infer_protagonist_from_text,
    personification_traits,
    suggest_name,
)
from app.services.preset_characters import PRESET_CHARACTERS, get_preset, get_presets


def _art(labels_confs, colors=None, scene_guess=""):
    """(label, confidence) 튜플 목록으로 ArtworkAnalysis를 만듭니다."""
    return ArtworkAnalysis(
        objects=[{"label": l, "confidence": c} for l, c in labels_confs],
        colors=list(colors or []),
        scene_guess=scene_guess,
    )


def _speech(text="", intent="", key_elements=None, emotion="joy", confidence=0.8):
    """SpeechIntent를 편의상 생성합니다."""
    return SpeechIntent(
        cleaned_text=text,
        intent=intent,
        key_elements=list(key_elements or []),
        emotion=emotion,
        confidence=confidence,
    )


@pytest.mark.parametrize(
    "label,expected",
    [
        ("사람", "person"),
        ("강아지", "animal"),
        ("비행기", "vehicle"),
        ("나무", "nature"),
        ("풍선", "object"),
        ("무지개", "nature"),
        ("공", "object"),
    ],
)
def test_classify_label_korean(label, expected):
    """한국어 라벨을 올바르게 분류합니다."""
    assert classify_label(label) == expected


@pytest.mark.parametrize(
    "label,expected",
    [
        ("boy", "person"),
        ("dog", "animal"),
        ("airplane", "vehicle"),
        ("sun", "nature"),
        ("ball", "object"),
        ("BUTTERFLY", "animal"),
        (" Car ", "vehicle"),
    ],
)
def test_classify_label_english(label, expected):
    """영어 라벨을 대소문자·공백 무시하고 분류합니다."""
    assert classify_label(label) == expected


def test_classify_label_unknown_defaults_to_object():
    """알 수 없는 라벨은 object로 기본 분류합니다."""
    assert classify_label("알 수 없는 무엇") == "object"
    assert classify_label("") == "object"


def test_person_wins_over_vehicle_and_nature():
    """사람은 탈것·자연보다 우선순위가 높습니다."""
    analyses = [_art([("비행기", 0.9), ("나무", 0.85), ("사람", 0.5)])]
    pick = choose_protagonist(analyses)
    assert pick.source == "artwork"
    assert pick.category == "person"
    assert pick.label == "사람"


def test_vehicle_wins_when_no_person():
    """사람이 없으면 탈것이 자연보다 우선합니다."""
    analyses = [_art([("나무", 0.95), ("비행기", 0.6)])]
    pick = choose_protagonist(analyses)
    assert pick.category == "vehicle"
    assert pick.label == "비행기"


def test_repeated_object_beats_single_appearance():
    """같은 카테고리라면 여러 장에 반복 등장한 대상이 우선합니다."""
    artwork1 = _art([("나무", 0.5)])
    artwork2 = _art([("나무", 0.5)])
    artwork3 = _art([("별", 0.99)])
    pick = choose_protagonist([artwork1, artwork2, artwork3])
    assert pick.label == "나무"


def test_bible_character_wins():
    """Story Bible의 기존 캐릭터가 그림에 등장하면 그것을 사용합니다."""
    bible_characters = [
        {
            "name": "핑핑",
            "kind": "animal",
            "immutable": {"species": "펭귄", "color": "흰색"},
            "mutable": {"personality": "용감함"},
        }
    ]
    analyses = [_art([("공룡", 0.9), ("핑핑", 0.4)])]
    pick = choose_protagonist(analyses, bible_characters=bible_characters)
    assert pick.source == "bible"
    assert pick.label == "핑핑"
    assert pick.suggested_name == "핑핑"
    assert pick.immutable["species"] == "펭귄"
    assert pick.confidence == 0.95


def test_bible_character_via_canonical_desc():
    """canonical_desc 중첩 구조의 캐릭터도 발화로 매칭됩니다."""
    bible_characters = [
        {
            "name": "핑핑",
            "kind": "animal",
            "canonical_desc": {"immutable": {"species": "펭귄"}, "mutable": {}},
        }
    ]
    speech = _speech(text="핑핑은 멋져요", key_elements=["핑핑"])
    pick = choose_protagonist(None, bible_characters=bible_characters, speech=speech)
    assert pick.source == "bible"
    assert pick.label == "핑핑"


def test_bible_character_absent_falls_back_to_artwork():
    """기존 캐릭터가 등장하지 않으면 원화 후보로 넘어갑니다."""
    bible_characters = [
        {
            "name": "핑핑",
            "kind": "animal",
            "immutable": {"species": "펭귄"},
            "mutable": {},
        }
    ]
    analyses = [_art([("공룡", 0.9)])]
    pick = choose_protagonist(analyses, bible_characters=bible_characters)
    assert pick.source == "artwork"
    assert pick.label == "공룡"


def test_speech_only_source():
    """그림이 없고 발화만 있으면 발화에서 주인공을 고릅니다."""
    pick = choose_protagonist(
        None, speech=_speech(text="비행기가 하늘을 날아요", key_elements=["비행기", "하늘"])
    )
    assert pick.source == "speech"
    assert pick.category == "vehicle"
    assert pick.label == "비행기"


def test_empty_analyses_list_uses_speech():
    """빈 원화 목록도 발화 경로로 넘어갑니다."""
    pick = choose_protagonist([], speech=_speech(text="강아지를 봤어요", key_elements=["강아지"]))
    assert pick.source == "speech"
    assert pick.category == "animal"
    assert pick.label == "강아지"


def test_preset_fallback_when_nothing():
    """아무 정보도 없으면 프리셋 기본 캐릭터를 사용합니다."""
    pick = choose_protagonist(None)
    assert pick.source == "preset"
    assert pick.suggested_name
    assert pick.immutable


def test_preset_fallback_respects_child_age():
    """프리셋 폴백은 아이 연령대를 반영합니다."""
    pick = choose_protagonist(None, child_age=4)
    assert pick.source == "preset"
    preset_names = [p["name"] for p in get_presets(4)]
    assert pick.suggested_name in preset_names


@pytest.mark.parametrize(
    "category,label,colors",
    [
        ("vehicle", "비행기", ["파랑"]),
        ("nature", "나무", ["초록"]),
        ("object", "풍선", ["빨강"]),
    ],
)
def test_personification_for_objects(category, label, colors):
    """탈것·자연·사물은 표정 있는 캐릭터로 의인화됩니다."""
    immutable, mutable = personification_traits(category, label, colors)
    assert immutable["personification"] is True
    assert "둥근 눈" in immutable["visual"]
    assert label in immutable["visual"]
    assert immutable["color"] == colors[0]
    assert mutable["personality"]
    assert mutable["likes"] == ""
    assert mutable["friend"] == ""


@pytest.mark.parametrize("category,label", [("person", "사람"), ("animal", "강아지")])
def test_no_personification_for_person_and_animal(category, label):
    """사람·동물은 의인화하지 않고 실제 특징만 기술합니다."""
    immutable, mutable = personification_traits(category, label)
    assert "personification" not in immutable
    assert "둥근 눈" not in immutable["visual"]


def test_chosen_object_protagonist_is_personified():
    """사물이 주인공으로 선정되면 의인화 특성이 함께 부여됩니다."""
    pick = choose_protagonist([_art([("비행기", 0.8)], colors=["하늘색"])])
    assert pick.immutable["personification"] is True
    assert "둥근 눈" in pick.immutable["visual"]
    assert pick.immutable["color"] == "하늘색"


@pytest.mark.parametrize(
    "label,category,expected_name",
    [
        ("해", "nature", "햇살이"),
        ("나무", "nature", "푸르미"),
        ("비행기", "vehicle", "붕붕이"),
        ("별", "nature", "반짝이"),
        ("구름", "nature", "몽실이"),
        ("자동차", "vehicle", "부릉이"),
        ("공", "object", "통통이"),
        ("sun", "nature", "햇살이"),
        ("dog", "animal", "멍멍이"),
    ],
)
def test_suggest_name_mapping(label, category, expected_name):
    """사전에 등록된 라벨은 아동 친화 애칭으로 매핑됩니다."""
    assert suggest_name(label, category) == expected_name


def test_suggest_name_fallback_for_unknown_label():
    """미등록 라벨은 카테고리별 기본 패턴으로 이름을 만듭니다.
    (person 폴백은 보통명사 '친구'가 이름이 되던 버그로 '방긋이'로 변경됨)"""
    from app.engines.name_guard import is_generic_name

    assert suggest_name("가방", "object") == "가동이"
    assert suggest_name("", "object") == "동이"
    assert suggest_name("낯선사람", "person") == "방긋이"
    assert suggest_name("낯선것", "vehicle") == "씽씽이"
    assert suggest_name("낯선것", "nature") == "자연친구"
    for result in [
        suggest_name("가방", "object"),
        suggest_name("", "object"),
        suggest_name("낯선사람", "person"),
        suggest_name("낯선것", "vehicle"),
        suggest_name("낯선것", "nature"),
    ]:
        assert isinstance(result, str) and len(result) > 0
        assert not is_generic_name(result)


def test_name_suggestions_catalog_size():
    """이름 사전은 20개 이상이며 값이 모두 비어있지 않습니다."""
    assert len(NAME_SUGGESTIONS) >= 20
    for value in NAME_SUGGESTIONS.values():
        assert isinstance(value, str) and len(value) > 0


def test_preset_catalog_schema():
    """프리셋 12종 카탈로그가 규약대로 구성되어 있는지 검증합니다."""
    assert len(PRESET_CHARACTERS) == 12
    keys = [c["key"] for c in PRESET_CHARACTERS]
    names = [c["name"] for c in PRESET_CHARACTERS]
    assert len(set(keys)) == 12 and len(set(names)) == 12
    assert set(names) == {
        "멍멍이",
        "야옹이",
        "깡총이",
        "쿵쿵이",
        "포근이",
        "삐삐",
        "반짝이",
        "몽실이",
        "붕붕이",
        "푸르미",
        "햇살이",
        "부릉이",
    }
    for entry in PRESET_CHARACTERS:
        assert set(entry) == {"key", "name", "kind", "emoji", "immutable", "mutable", "age_hint"}
        immutable = entry["immutable"]
        assert {"species", "color", "visual", "personification"} <= set(immutable)
        assert immutable["personification"] is True
        assert "둥근 눈" in immutable["visual"]
        assert "파스텔" in immutable["color"]
        assert entry["age_hint"] in {"3-5", "6-7", "8-9", "all"}
        mutable = entry["mutable"]
        assert {"personality", "likes", "friend"} <= set(mutable)
        assert mutable["personality"] and mutable["likes"] == "" and mutable["friend"] == ""


def test_get_presets_filtering():
    """get_presets가 연령 필터링과 방어적 복사를 수행하는지 검증합니다."""
    assert len(get_presets()) == 12
    young = get_presets(4)
    assert young
    for entry in young:
        hint = entry["age_hint"]
        if hint != "all":
            lo, hi = (int(x) for x in hint.split("-"))
            assert lo <= 4 <= hi
    assert get_presets(99)
    returned = get_presets()
    returned[0]["immutable"]["species"] = "오염됨"
    returned[0]["name"] = "오염됨"
    assert PRESET_CHARACTERS[0]["immutable"]["species"] != "오염됨"
    assert PRESET_CHARACTERS[0]["name"] != "오염됨"
    assert get_presets()[0]["name"] != "오염됨"


def test_get_preset_by_key():
    """get_preset이 key로 프리셋을 찾고 잘못된 입력에는 None을 반환합니다."""
    assert get_preset("puppy")["name"] == "멍멍이"
    assert get_preset("  PUPPY  ")["name"] == "멍멍이"
    assert get_preset("nope") is None
    assert get_preset("") is None
    assert get_preset(None) is None


def test_choose_protagonist_is_defensive():
    """비정상 입력에도 예외 없이 ProtagonistPick을 반환합니다."""
    cases = [
        choose_protagonist(None),
        choose_protagonist([]),
        choose_protagonist([_art([])]),
        choose_protagonist([ArtworkAnalysis(objects=None)]),
        choose_protagonist([_art([("", 0.5)])]),
        choose_protagonist([ArtworkAnalysis(objects=["not-a-dict", {"label": "나무"}])]),
        choose_protagonist([None]),
        choose_protagonist(None, bible_characters=["not-a-dict", {}]),
    ]
    for pick in cases:
        assert isinstance(pick, ProtagonistPick)
        assert pick.source
        assert isinstance(pick.confidence, float)
    pick = choose_protagonist([ArtworkAnalysis(objects=["not-a-dict", {"label": "나무"}])])
    assert pick.source == "artwork" and pick.label == "나무"


def test_pick_to_dict():
    """to_dict가 모든 필드를 평범한 dict로 반환합니다."""
    pick = choose_protagonist([_art([("사람", 0.7)])])
    d = pick.to_dict()
    assert set(d) == {
        "source",
        "label",
        "category",
        "suggested_name",
        "immutable",
        "mutable",
        "confidence",
        "reason",
        "needs_visual_generation",
    }
    assert d["source"] == "artwork"
    assert isinstance(d["confidence"], float)
    assert d["reason"]


def test_category_priority_ordering():
    """카테고리 우선순위가 person < animal < vehicle < nature < object 순입니다."""
    assert (
        CATEGORY_PRIORITY["person"]
        < CATEGORY_PRIORITY["animal"]
        < CATEGORY_PRIORITY["vehicle"]
        < CATEGORY_PRIORITY["nature"]
        < CATEGORY_PRIORITY["object"]
    )


# ---------------------------------------------------------------------------
# 주인공 명시 탐지 + 가상 주인공 생성 (LLM 보조 포함)
# ---------------------------------------------------------------------------


class TestExplicitProtagonist:
    """발화 명시 주인공 탐지·가상 생성 테스트."""

    def test_explicit_speech_beats_artwork(self):
        """발화에 명시된 주인공이 원화 후보보다 우선합니다."""
        analyses = [_art([("나무", 0.9)], colors=["초록"])]
        speech = _speech(text="주인공은 파란 로봇이야", key_elements=["나무"])
        pick = choose_protagonist(analyses, speech=speech)

        assert pick.source == "speech"
        assert pick.label == "로봇"
        assert pick.category == "object"
        assert pick.immutable["species"] == "로봇"
        assert pick.immutable["color"] == "파랑"
        assert pick.needs_visual_generation is True
        assert "가상 생성" in pick.reason

    def test_detect_name_and_species_combo(self):
        """'종류 + 이름' 결합형에서 이름과 종류를 분리합니다."""
        result = detect_explicit_protagonist("토끼 토토가 딸기를 먹었어")

        assert result["name"] == "토토"
        assert result["species"] == "토끼"
        assert result["color"] is None
        assert result["confidence"] == 0.8
        assert result["method"] == "rule"

    def test_no_explicit_marker_uses_artwork(self):
        """주인공 명시가 없으면 원화 기반으로 선정합니다."""
        assert detect_explicit_protagonist("딸기 언덕에서 놀았어") is None

        pick = choose_protagonist(
            [_art([("사람", 0.8)])],
            speech=_speech(text="딸기 언덕에서 놀았어", key_elements=["딸기"]),
        )
        assert pick.source == "artwork"
        assert pick.label == "사람"
        assert pick.needs_visual_generation is False

    def test_bible_beats_explicit_speech(self):
        """Story Bible 기존 캐릭터가 발화 명시보다 우선합니다."""
        bible = [{"name": "핑핑", "immutable": {"species": "펭귄"}, "mutable": {}}]
        speech = _speech(text="핑핑이가 파란 로봇이랑 놀았어")
        pick = choose_protagonist(None, bible_characters=bible, speech=speech)

        assert pick.source == "bible"
        assert pick.label == "핑핑"

    @pytest.mark.asyncio
    async def test_llm_called_when_rule_finds_nothing(self):
        """규칙이 못 잡으면 LLM 보조가 호출됩니다."""
        response = json.dumps(
            {
                "has_explicit_protagonist": True,
                "name": "반짝이",
                "species": "유니콘",
                "color": "분홍",
                "visual_details": "무지개 갈기가 있는 유니콘",
                "personality_hints": ["용감함"],
                "confidence": 0.85,
            },
            ensure_ascii=False,
        )
        adapter = MockAdapter(response)
        router = LLMRouter({"mock": adapter}, "mock")

        pick = await choose_protagonist_async(
            None, speech=_speech(text="오늘 재밌었어"), router=router, db=None
        )

        assert len(adapter.calls) == 1
        assert pick.source == "speech"
        assert pick.label == "유니콘"
        assert pick.suggested_name == "반짝이"
        assert pick.immutable["color"] == "분홍"
        assert pick.mutable["personality"] == "용감함"
        assert pick.needs_visual_generation is True

    @pytest.mark.asyncio
    async def test_router_none_skips_llm(self):
        """router가 None이면 LLM 없이 규칙 결과만 사용합니다."""
        pick = await choose_protagonist_async(
            None,
            speech=_speech(text="강아지를 봤어요", key_elements=["강아지"]),
            router=None,
        )

        assert pick.source == "speech"
        assert pick.label == "강아지"
        assert pick.category == "animal"

    @pytest.mark.asyncio
    async def test_high_confidence_rule_skips_llm(self):
        """규칙 확신도가 높으면 LLM을 호출하지 않습니다."""
        adapter = MockAdapter("{}")
        router = LLMRouter({"mock": adapter}, "mock")

        pick = await choose_protagonist_async(
            None, speech=_speech(text="주인공은 파란 로봇이야"), router=router, db=None
        )

        assert adapter.calls == []
        assert pick.label == "로봇"

    @pytest.mark.asyncio
    async def test_llm_broken_json_falls_back_to_artwork(self):
        """LLM이 깨진 JSON만 주면 예외 없이 원화 기반으로 진행합니다."""
        adapter = MockAdapter("not-json{{{")
        router = LLMRouter({"mock": adapter}, "mock")

        pick = await choose_protagonist_async(
            [_art([("사람", 0.7)])],
            speech=_speech(text="오늘 재밌었어"),
            router=router,
            db=None,
        )

        assert len(adapter.calls) == 2
        assert pick.source == "artwork"
        assert pick.label == "사람"

    @pytest.mark.asyncio
    async def test_infer_protagonist_returns_none_on_broken_json(self):
        """깨진 JSON이면 1회 재시도 후 None을 반환합니다(예외 없음)."""
        adapter = MockAdapter("<<<>>>")
        router = LLMRouter({"mock": adapter}, "mock")

        result = await infer_protagonist_from_text(None, router, "주인공은 로봇이야")

        assert result is None
        assert len(adapter.calls) == 2

    @pytest.mark.asyncio
    async def test_infer_protagonist_returns_none_when_not_explicit(self):
        """명시 주인공이 아니라고 판정되면 None을 반환합니다."""
        adapter = MockAdapter(json.dumps({"has_explicit_protagonist": False}))
        router = LLMRouter({"mock": adapter}, "mock")

        result = await infer_protagonist_from_text(None, router, "주인공은 로봇이야")

        assert result is None
        assert len(adapter.calls) == 1

    def test_build_virtual_protagonist_personifies_object(self):
        """사물 카테고리의 가상 주인공은 의인화됩니다."""
        pick = build_virtual_protagonist(
            {
                "species": "로봇",
                "color": "파랑",
                "personality_hints": ["씩씩함"],
                "confidence": 0.9,
            }
        )

        assert pick.category == "object"
        assert pick.immutable["personification"] is True
        assert "둥근 눈" in pick.immutable["visual"]
        assert "로봇" in pick.immutable["visual"]
        assert pick.immutable["color"] == "파랑"
        assert pick.mutable["personality"] == "씩씩함"
        assert pick.suggested_name == "삐삐"
        assert pick.needs_visual_generation is True
        assert pick.source == "speech"

    def test_build_virtual_protagonist_no_personification_for_animal(self):
        """동물 카테고리는 의인화하지 않고 수식어만 반영합니다."""
        pick = build_virtual_protagonist(
            {"species": "강아지", "color": "갈색", "modifiers": ["날개 달린"]}
        )

        assert pick.category == "animal"
        assert "personification" not in pick.immutable
        assert pick.immutable["modifiers"] == ["날개 달린"]
        assert "날개 달린" in pick.immutable["visual"]

    def test_build_virtual_protagonist_defensive(self):
        """비정상 입력에도 예외 없이 ProtagonistPick을 반환합니다."""
        pick_none = build_virtual_protagonist(None)
        pick_empty = build_virtual_protagonist({})

        assert isinstance(pick_none, ProtagonistPick)
        assert isinstance(pick_empty, ProtagonistPick)
        assert pick_none.label == "친구"
        assert pick_empty.label == "친구"
        assert pick_none.suggested_name
        assert pick_empty.suggested_name

    def test_sync_choose_protagonist_uses_rule_without_llm(self):
        """동기 함수는 LLM 없이 규칙 탐지로 발화 명시를 우선합니다."""
        pick = choose_protagonist(
            [_art([("나무", 0.9)])], speech=_speech(text="주인공은 큰 공룡이야")
        )

        assert pick.source == "speech"
        assert pick.label == "공룡"
        assert pick.category == "animal"
        assert "큰" in pick.immutable.get("modifiers", [])

    def test_speech_implicit_source(self):
        """명시가 없고 key_elements만 있으면 speech_implicit이 됩니다."""
        pick = choose_protagonist(None, speech=_speech(text="", key_elements=["비행기", "하늘"]))

        assert pick.source == "speech_implicit"
        assert pick.label == "비행기"
        assert pick.category == "vehicle"

    def test_explicit_protagonist_found_in_artwork_skips_generation(self):
        """명시된 주인공이 그림에도 있으면 가상 생성이 필요 없습니다."""
        analyses = [_art([("강아지", 0.9)], colors=["갈색"])]
        speech = _speech(text="주인공은 강아지야")
        pick = choose_protagonist(analyses, speech=speech)

        assert pick.source == "speech"
        assert pick.label == "강아지"
        assert pick.needs_visual_generation is False
        assert pick.immutable["color"] == "갈색"
        assert "원화" in pick.reason

    def test_text_argument_overrides_speech(self):
        """text 인자가 speech.cleaned_text보다 우선합니다."""
        pick = choose_protagonist(
            None, speech=_speech(text="강아지를 봤어요"), text="주인공은 파란 로봇이야"
        )

        assert pick.label == "로봇"
        assert pick.immutable["color"] == "파랑"

    def test_detect_explicit_protagonist_is_defensive(self):
        """비정상 입력에도 예외 없이 None을 반환합니다."""
        assert detect_explicit_protagonist(None) is None
        assert detect_explicit_protagonist("") is None
        assert detect_explicit_protagonist("   ") is None
        assert detect_explicit_protagonist(123) is None

    def test_pick_to_dict_includes_needs_visual_generation(self):
        """to_dict에 needs_visual_generation 키가 포함됩니다."""
        pick = choose_protagonist([_art([("사람", 0.7)])])
        d = pick.to_dict()

        assert set(d.keys()) == {
            "source",
            "label",
            "category",
            "suggested_name",
            "immutable",
            "mutable",
            "confidence",
            "reason",
            "needs_visual_generation",
        }
        assert d["needs_visual_generation"] is False


class TestBibleProtagonistRegression:
    """Bible 캐릭터가 부분 문자열 매칭으로 발화 명시 캐릭터를 탈취하는 버그 회귀 테스트."""

    def test_field_repro_blue_robot_not_hijacked_by_bible(self):
        """필드 재현: 공(ball) 레이블이 공룡(dinosaur) 종과 매칭되어 핑핑이가 삐용을 탈취하던 버그."""
        bible = [
            {
                "name": "핑핑",
                "kind": "creature",
                "immutable": {"species": "공룡", "color": "보라색"},
                "mutable": {"personality": "겁이 많음", "likes": "딸기"},
            },
            {
                "name": "토토",
                "kind": "creature",
                "immutable": {"species": "토끼", "color": "흰색"},
                "mutable": {},
            },
        ]
        analyses = [
            _art([("로봇", 0.9)], colors=["파랑"]),
            _art([("나무", 0.9)], colors=["녹색"]),
            _art([("해", 0.8)], colors=["노란색"]),
        ]
        speech = _speech(
            text="주인공은 파란 로봇 삐용이야. 삐용이가 나무 아래에서 해님이랑 친구가 되는 이야기를 만들어줘.",
            intent="로봇 삐용과 해님이 친구가 되는 이야기 만들기",
            key_elements=["로봇 삐용", "해님", "나무"],
            confidence=0.9,
        )
        pick = choose_protagonist(
            analyses,
            bible_characters=bible,
            speech=speech,
            child_age=5,
            text=speech.cleaned_text,
        )
        assert pick.source == "speech"
        assert pick.suggested_name == "삐용"
        assert pick.label == "로봇"
        assert pick.immutable["color"] == "파랑"
        assert pick.suggested_name != "핑핑"
        assert pick.suggested_name != "토토"

    def test_field_repro_with_real_vision_labels_needs_generation(self):
        """실제 비전 모델 출력(로봇 레이블 없음)으로 재현: 공(ball)이 공룡(dinosaur)과 매칭되던 버그."""
        bible = [
            {
                "name": "핑핑",
                "kind": "creature",
                "immutable": {"species": "공룡", "color": "보라색"},
                "mutable": {"personality": "겁이 많음", "likes": "딸기"},
            },
            {
                "name": "토토",
                "kind": "creature",
                "immutable": {"species": "토끼", "color": "흰색"},
                "mutable": {},
            },
        ]
        # 공(ball) 레이블이 공룡(dinosaur) 종과 부분 문자열 매칭되던 버그가 있었음
        analyses = [
            _art(
                [("사각형", 0.9), ("원", 0.9)],
                colors=["파랑", "빨강"],
                scene_guess="얼굴 모양의 추상적 표현",
            ),
            _art(
                [("나무", 0.9), ("공", 0.7)],
                colors=["녹색", "갈색"],
                scene_guess="나무와 두 개의 공이 있는 정원",
            ),
            _art(
                [("큰 원", 0.9)],
                colors=["노란색"],
                scene_guess="중앙에 큰 원",
            ),
        ]
        speech = _speech(
            text="주인공은 파란 로봇 삐용이야. 삐용이가 나무 아래에서 해님이랑 친구가 되는 이야기를 만들어줘.",
            intent="로봇 삐용과 해님이 친구가 되는 이야기 만들기",
            key_elements=["로봇 삐용", "해님", "나무"],
            confidence=0.9,
        )
        pick = choose_protagonist(
            analyses,
            bible_characters=bible,
            speech=speech,
            child_age=5,
            text=speech.cleaned_text,
        )
        assert pick.source == "speech"
        assert pick.suggested_name == "삐용"
        assert pick.needs_visual_generation is True

    def test_speech_name_existing_in_bible_is_reused(self):
        """발화에서 명시된 이름이 Bible에 있으면 신규 생성이 아닌 재사용."""
        bible = [
            {
                "name": "핑핑",
                "kind": "creature",
                "immutable": {"species": "공룡", "color": "보라색"},
                "mutable": {"likes": "딸기"},
            },
        ]
        speech = _speech(
            text="핑핑이가 딸기를 먹었어",
            key_elements=["핑핑", "딸기"],
        )
        analyses = [_art([("나무", 0.9)])]
        pick = choose_protagonist(
            analyses,
            bible_characters=bible,
            speech=speech,
            child_age=5,
            text=speech.cleaned_text,
        )
        assert pick.source == "bible"
        assert pick.suggested_name == "핑핑"
        assert pick.label == "핑핑"
        assert pick.immutable["species"] == "공룡"
        assert pick.confidence == 0.95

    def test_bible_unmentioned_falls_back_to_artwork(self):
        """Bible 캐릭터가 발화·그림에 언급되지 않으면 원화로 폴백."""
        bible = [
            {
                "name": "핑핑",
                "kind": "creature",
                "immutable": {"species": "공룡"},
                "mutable": {},
            },
        ]
        analyses = [_art([("공", 0.8), ("나무", 0.9)])]
        speech = _speech(text="오늘 재밌게 놀았어", key_elements=["놀이"])
        pick = choose_protagonist(
            analyses,
            bible_characters=bible,
            speech=speech,
            child_age=5,
            text=speech.cleaned_text,
        )
        assert pick.source == "artwork"
        assert pick.suggested_name != "핑핑"
        assert pick.label in {"공", "나무"}

    def test_preset_only_when_nothing_anywhere(self):
        """모든 곳에서 주인공을 찾을 수 없을 때만 프리셋 사용."""
        bible = [
            {
                "name": "핑핑",
                "kind": "creature",
                "immutable": {"species": "공룡"},
                "mutable": {},
            },
        ]
        pick = choose_protagonist(
            None,
            bible_characters=bible,
            speech=None,
            child_age=5,
        )
        assert pick.source == "preset"
        assert isinstance(pick, ProtagonistPick)


@pytest.mark.asyncio
async def test_async_field_repro_not_hijacked_by_bible():
    """비동기 버전: 공(ball) 레이블이 공룡(dinosaur) 종과 매칭되어 탈취하던 버그."""
    bible = [
        {
            "name": "핑핑",
            "kind": "creature",
            "immutable": {"species": "공룡", "color": "보라색"},
            "mutable": {"personality": "겁이 많음", "likes": "딸기"},
        },
        {
            "name": "토토",
            "kind": "creature",
            "immutable": {"species": "토끼", "color": "흰색"},
            "mutable": {},
        },
    ]
    analyses = [
        _art([("로봇", 0.9)], colors=["파랑"]),
        _art([("나무", 0.9)], colors=["녹색"]),
        _art([("해", 0.8)], colors=["노란색"]),
    ]
    speech = _speech(
        text="주인공은 파란 로봇 삐용이야. 삐용이가 나무 아래에서 해님이랑 친구가 되는 이야기를 만들어줘.",
        intent="로봇 삐용과 해님이 친구가 되는 이야기 만들기",
        key_elements=["로봇 삐용", "해님", "나무"],
        confidence=0.9,
    )
    pick = await choose_protagonist_async(
        analyses,
        bible_characters=bible,
        speech=speech,
        child_age=5,
        router=None,
        db=None,
        text=speech.cleaned_text,
    )
    assert pick.source == "speech"
    assert pick.suggested_name == "삐용"
