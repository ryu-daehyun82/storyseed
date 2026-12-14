"""보통명사·부사가 캐릭터 고유명사로 등록되지 않도록 막는 이름 가드 단위 테스트."""

import pytest

from app.engines.name_guard import (
    GENERIC_NAME_BLOCKLIST,
    normalize_name,
    is_generic_name,
    sanitize_character_name,
)
from app.engines.protagonist import (
    detect_explicit_protagonist,
    suggest_name,
    _is_name_like,
)
from app.services.bible_service import is_registerable_name


class TestGenericNounsAreRejected:
    """기본 보통명사는 이름으로 거부되어야 한다."""

    @pytest.mark.parametrize(
        "generic_noun",
        [
            "함께", "친구", "친구들", "인형", "아이", "아이들", "사람", "동물",
            "우리", "모두", "그것", "엄마", "아빠", "가족", "선생님", "무엇",
            "누구", "여기", "거기",
        ],
    )
    def test_all_blocklist_items_rejected(self, generic_noun):
        """블록리스트의 모든 항목이 is_generic_name으로 True를 반환해야 한다."""
        assert is_generic_name(generic_noun) is True, f"'{generic_noun}'이 거부되지 않았다"

    def test_blocklist_constant_covers_reported_bug_cases(self):
        """실제 버그로 보고된 이름들이 블록리스트에 실려 있어야 한다."""
        for noun in ("함께", "친구", "인형"):
            assert noun in GENERIC_NAME_BLOCKLIST, f"'{noun}'이 블록리스트에 없다"


class TestParticleOnlyNamesAreRejected:
    """조사만으로 이루어진 토큰은 거부되어야 한다."""

    @pytest.mark.parametrize(
        "particle",
        ["은", "는", "이", "가", "을", "를", "도", "와", "랑", "에게"],
    )
    def test_particles_rejected(self, particle):
        """조사 단독은 이름이 될 수 없다."""
        assert is_generic_name(particle) is True, f"조사 '{particle}'이 거부되지 않았다"


class TestNameEqualToSpeciesIsRejected:
    """이름이 종(species)과 같으면 거부되어야 한다."""

    @pytest.mark.parametrize(
        "name,species",
        [
            ("토끼", "토끼"),
            ("공룡", "공룡"),
            (" 토 끼 ", "토끼"),
            ("토끼", " 토끼 "),
            ("TIGER", "tiger"),
        ],
    )
    def test_name_equals_species_rejected(self, name, species):
        """이름이 종과 같으면 거부되어야 한다."""
        assert is_generic_name(name, species=species) is True, (
            f"이름=종 '{name}' vs '{species}'이 거부되지 않았다"
        )


class TestRealChildGivenNamesAreAccepted:
    """아이가 지은 진짜 이름은 반드시 통과해야 한다(거짓 양성 방지 — 가장 중요)."""

    @pytest.mark.parametrize(
        "proper_name",
        [
            "토토", "핑핑", "삐용", "깡총이", "몽실이", "알록이", "햇살이",
            "달래", "용동이", "쿵쿵이", "반짝이", "붕붕이", "방긋이",
            "Toto", "Bora",
        ],
    )
    def test_proper_names_accepted_without_species(self, proper_name):
        """고유명사는 거부되지 않아야 한다."""
        assert is_generic_name(proper_name) is False, f"고유명사 '{proper_name}'이 거부되었다"

    @pytest.mark.parametrize(
        "proper_name,species",
        [
            ("핑핑", "공룡"),
            ("토토", "토끼"),
            ("깡총이", "강아지"),
            ("반짝이", "별"),
        ],
    )
    def test_proper_names_accepted_with_species(self, proper_name, species):
        """고유명사는 species를 함께 줘도 거부되지 않아야 한다."""
        assert is_generic_name(proper_name, species=species) is False, (
            f"고유명사 '{proper_name}'(종: {species})이 거부되었다"
        )

    def test_unknown_new_name_is_kept(self):
        """목록에 없는 새 이름은 '들린 그대로 유지' 규칙대로 통과해야 한다."""
        for heard in ("뿌뿌", "콩콩이", "라라", "슈슈", "또또"):
            assert is_generic_name(heard) is False, f"새 이름 '{heard}'이 거부되었다"
            assert sanitize_character_name(heard) == heard


class TestBlocklistMatchingIsExactNotSubstring:
    """블록리스트 매칭은 완전 일치여야 하며 부분 문자열 매칭이면 안 된다."""

    @pytest.mark.parametrize(
        "substring_name",
        ["동물친구", "자연친구", "토끼친구", "친구야호", "함께나라"],
    )
    def test_substring_containing_blocklist_accepted(self, substring_name):
        """블록리스트 단어를 포함하지만 전체가 아닌 이름은 수용되어야 한다."""
        assert is_generic_name(substring_name) is False, (
            f"'{substring_name}'이 부분 매칭으로 거부되었다"
        )


class TestEmptyAndGarbageNamesAreRejected:
    """빈 이름이나 문장부호뿐인 값은 거부되어야 한다."""

    @pytest.mark.parametrize("invalid_name", [None, "", "   ", "!!!", "…"])
    def test_empty_garbage_rejected(self, invalid_name):
        """공백·None·특수문자만 있는 이름은 거부되어야 한다."""
        assert is_generic_name(invalid_name) is True, (
            f"유효하지 않은 이름 {repr(invalid_name)}이 거부되지 않았다"
        )

    def test_normalize_name_is_safe(self):
        """normalize_name은 None/비문자열에도 예외를 던지지 않는다."""
        assert normalize_name(None) == ""
        assert normalize_name(" 핑 핑 ") == "핑핑"
        assert normalize_name(123) == "123"


class TestSanitizeCharacterName:
    """sanitize_character_name의 정화 및 폴백 로직을 검증한다."""

    def test_valid_name_is_returned_stripped(self):
        """유효한 이름은 그대로(strip) 반환되어야 한다."""
        result = sanitize_character_name("핑핑", "공룡")
        assert result == "핑핑", f"expected '핑핑', got {repr(result)}"

    def test_name_with_whitespace_is_stripped(self):
        """공백이 있는 이름은 strip되어야 한다."""
        result = sanitize_character_name(" 토토 ")
        assert result == "토토", f"expected '토토', got {repr(result)}"

    def test_generic_name_falls_back_to_valid_fallback(self):
        """보통명사는 작명 로직이 만든 fallback으로 대체되어야 한다."""
        result = sanitize_character_name("함께", "토끼", fallback="깡총이")
        assert result == "깡총이", f"fallback이 사용되지 않았다: {repr(result)}"

    def test_generic_name_without_fallback_returns_none(self):
        """보통명사인데 fallback이 없으면 None(이름 없는 등장인물)을 반환해야 한다."""
        result = sanitize_character_name("함께", "토끼")
        assert result is None, f"expected None, got {repr(result)}"

    def test_fallback_is_also_validated(self):
        """fallback도 보통명사면 None을 반환해야 한다."""
        result = sanitize_character_name("친구", "아이들", fallback="친구")
        assert result is None, f"fallback이 보통명사인데 사용되었다: {repr(result)}"

    def test_fallback_with_whitespace_is_stripped(self):
        """fallback도 strip되어야 한다."""
        result = sanitize_character_name("함께", "토끼", fallback=" 깡총이 ")
        assert result == "깡총이", f"fallback이 strip되지 않았다: {repr(result)}"


class TestIsRegisterableName:
    """bible_service.is_registerable_name은 is_generic_name의 반대를 반환해야 한다."""

    def test_generic_name_not_registerable(self):
        """보통명사는 등록 불가여야 한다."""
        assert is_registerable_name("함께") is False, "'함께'가 등록 가능으로 판정되었다"
        assert is_registerable_name("인형") is False, "'인형'이 등록 가능으로 판정되었다"

    def test_proper_name_registerable(self):
        """고유명사는 등록 가능해야 한다."""
        assert is_registerable_name("핑핑") is True, "'핑핑'이 등록 불가로 판정되었다"
        assert is_registerable_name("삐용") is True, "'삐용'이 등록 불가로 판정되었다"

    def test_name_equal_to_species_not_registerable(self):
        """이름이 종과 같으면 등록 불가여야 한다."""
        assert is_registerable_name("토끼", "토끼") is False, "이름=종이 등록 가능으로 판정되었다"


class TestDetectExplicitProtagonistDoesNotTakeCommonNounAsName:
    """detect_explicit_protagonist가 보통명사를 이름으로 오인하면 안 된다."""

    def test_common_noun_not_extracted_as_name_case1(self):
        """'함께'는 이름으로 추출되면 안 된다(실제 버그 문장)."""
        result = detect_explicit_protagonist("파랑 토끼 함께도 무지개 다리로 올라왔어요")
        if result is not None:
            assert result.get("name") != "함께", f"보통명사 '함께'가 이름으로 추출되었다: {result}"

    def test_common_noun_not_extracted_as_name_case2(self):
        """'인형'은 이름으로 추출되면 안 된다(실제 버그 문장)."""
        result = detect_explicit_protagonist("공룡 인형이 있어요")
        if result is not None:
            assert result.get("name") != "인형", f"보통명사 '인형'이 이름으로 추출되었다: {result}"

    def test_proper_name_is_extracted_correctly(self):
        """고유명사 '핑핑'은 그대로 추출되어야 한다."""
        result = detect_explicit_protagonist("공룡 핑핑이가 있어요")
        assert result is not None, "결과가 None이다"
        assert result.get("name") == "핑핑", f"'핑핑'이 정상 추출되지 않았다: {result}"

    def test_another_proper_name_extracted_correctly(self):
        """고유명사 '토토'는 그대로 추출되어야 한다."""
        result = detect_explicit_protagonist("토끼 토토가 뛰어요")
        assert result is not None, "결과가 None이다"
        assert result.get("name") == "토토", f"'토토'가 정상 추출되지 않았다: {result}"


class TestIsNameLikeRejectsGenericTokens:
    """_is_name_like는 보통명사 토큰을 거부하고 진짜 이름은 통과시켜야 한다."""

    @pytest.mark.parametrize(
        "raw_token,cleaned",
        [
            ("함께", "함께"),
            ("인형이", "인형"),
            ("친구들이", "친구들"),
            ("엄마가", "엄마"),
        ],
    )
    def test_generic_token_is_not_name_like(self, raw_token, cleaned):
        """보통명사는 이름처럼 판정되면 안 된다."""
        assert _is_name_like(raw_token, cleaned) is False, (
            f"보통명사 '{raw_token}'(정제 '{cleaned}')이 이름으로 판정되었다"
        )

    @pytest.mark.parametrize(
        "raw_token,cleaned",
        [
            ("토토가", "토토"),
            ("핑핑이", "핑핑"),
            ("깡총이가", "깡총이"),
        ],
    )
    def test_proper_name_token_is_name_like(self, raw_token, cleaned):
        """고유명사는 이름으로 판정되어야 한다."""
        assert _is_name_like(raw_token, cleaned) is True, (
            f"고유명사 '{raw_token}'(정제 '{cleaned}')이 이름으로 판정되지 않았다"
        )


class TestSuggestNameNeverReturnsBareCommonNoun:
    """suggest_name은 보통명사 그 자체를 반환하면 안 된다."""

    @pytest.mark.parametrize(
        "label,category",
        [
            ("토끼", "animal"),
            ("공룡", "animal"),
            ("구름", "nature"),
            ("낯선사람", "person"),
            ("가방", "object"),
            ("낯선것", "vehicle"),
            ("낯선것", "nature"),
        ],
    )
    def test_suggested_name_is_not_generic(self, label, category):
        """작명 결과가 보통명사로 판정되면 안 된다."""
        suggested = suggest_name(label, category)
        assert suggested is not None
        assert is_generic_name(suggested) is False, (
            f"suggest_name('{label}', '{category}')가 보통명사 '{suggested}'을 반환했다"
        )

    def test_person_fallback_is_not_bare_friend(self):
        """사람 카테고리 폴백이 맨 '친구'가 되던 회귀를 막는다."""
        suggested = suggest_name("낯선사람", "person")
        assert suggested != "친구", "suggest_name('낯선사람','person')이 보통명사 '친구'를 반환했다"


from app.engines.protagonist import ProtagonistPick, _sanitize_pick


class TestSanitizePickPreservesBibleCharacters:
    """Bible에서 재사용하는 기존 캐릭터 이름은 정화 대상이 아니다."""

    def test_bible_source_name_is_never_changed(self):
        """Bible 소스의 이름은 name==species 규칙에 걸려도 보존된다."""
        pick = ProtagonistPick(
            source="bible",
            label="달래",
            category="object",
            suggested_name="달래",
            immutable={"species": "달래"},
            mutable={},
            confidence=0.9,
            reason="기존 캐릭터",
        )
        result = _sanitize_pick(pick)
        assert result.suggested_name == "달래", f"예상: '달래', 실제: '{result.suggested_name}'"
        assert result.reason == "기존 캐릭터", f"reason이 변경됨: '{result.reason}'"

    def test_bible_source_generic_name_is_also_preserved(self):
        """Bible 소스의 보통명사는 본문 일치를 위해 보존된다(정리는 DB 쪽에서)."""
        pick = ProtagonistPick(
            source="bible",
            label="토끼",
            category="animal",
            suggested_name="함께",
            immutable={"species": "토끼"},
            mutable={},
            confidence=0.85,
            reason="기존 캐릭터",
        )
        result = _sanitize_pick(pick)
        assert result.suggested_name == "함께", f"예상: '함께', 실제: '{result.suggested_name}'"

    def test_non_bible_generic_name_is_renamed(self):
        """Bible이 아닌 소스의 보통명사는 작명 로직으로 대체된다."""
        pick = ProtagonistPick(
            source="speech",
            label="토끼",
            category="animal",
            suggested_name="함께",
            immutable={"species": "토끼"},
            mutable={},
            confidence=0.8,
            reason="발화에서 추출",
        )
        result = _sanitize_pick(pick)
        assert result.suggested_name != "함께", f"이름이 변경되어야 함: '{result.suggested_name}'"
        assert is_generic_name(result.suggested_name) is False, (
            f"'{result.suggested_name}'은 여전히 보통명사다"
        )
        assert "보통명사" in result.reason, f"reason에 사유가 없다: '{result.reason}'"

    def test_non_bible_real_name_is_untouched(self):
        """Bible이 아닌 소스라도 진짜 이름은 그대로 유지된다."""
        pick = ProtagonistPick(
            source="speech",
            label="공룡",
            category="animal",
            suggested_name="핑핑",
            immutable={"species": "공룡"},
            mutable={},
            confidence=0.9,
            reason="발화에서 추출",
        )
        result = _sanitize_pick(pick)
        assert result.suggested_name == "핑핑", f"예상: '핑핑', 실제: '{result.suggested_name}'"
        assert result.reason == "발화에서 추출", f"reason이 변경됨: '{result.reason}'"

    def test_sanitize_pick_handles_none(self):
        """None 입력을 안전하게 처리한다."""
        assert _sanitize_pick(None) is None


class TestLongChildNamesAreAllowed:
    """아이가 지은 긴 이름을 길이 규칙이 잘라내지 않는다."""

    @pytest.mark.parametrize(
        "name",
        ["무지개공주님", "반짝반짝별님", "알록달록이", "쿵쿵쿵이"],
    )
    def test_valid_long_child_names_are_not_generic(self, name):
        """아동 창작 이름은 길어도 보통명사가 아니다."""
        assert is_generic_name(name) is False, f"'{name}'이 보통명사로 판정됨"

    @pytest.mark.parametrize(
        "name",
        ["무지개다리로올라왔어요", "우리같이놀자고말했어요"],
    )
    def test_sentence_like_names_are_generic(self, name):
        """서술구(문장)는 이름으로 인정되지 않는다."""
        assert is_generic_name(name) is True, f"'{name}'이 유효한 이름으로 판정됨"


class TestKinshipTermsAreRejected:
    """친족·관계어는 이름으로 인정되지 않는다.

    발화 파싱이 "토끼 친부랑" 처럼 라벨 다음 토큰을 이름으로 채택해
    스토리 바이블에 '친부' 캐릭터가 등록된 실사례가 있었다(2026-08-05 데이터).
    """

    @pytest.mark.parametrize(
        "term",
        [
            "친부", "친모", "생부", "생모", "부모", "어머니", "아버지",
            "할머니", "할아버지", "외할머니", "형", "누나", "오빠", "언니",
            "동생", "형제", "자매", "삼촌", "이모", "고모", "사촌", "친척",
            "조카", "아기", "어른", "어린이", "아저씨", "아줌마", "짝꿍",
            "언니들", "동생들", "어른들",
        ],
    )
    def test_kinship_terms_rejected(self, term):
        """친족·관계어는 거부되어야 한다."""
        assert is_generic_name(term) is True, f"'{term}'이 이름으로 통과됨"

    @pytest.mark.parametrize("name", ["토토", "핑핑", "초코", "달님", "뭉치"])
    def test_real_names_still_pass(self, name):
        """관계어를 막는 규칙이 실제 이름을 잡아채지 않는다."""
        assert is_generic_name(name) is False, f"'{name}'이 보통명사로 판정됨"
