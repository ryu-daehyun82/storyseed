"""3인칭 대명사 금지 규칙 테스트 — 회귀(7쪽 전부 검출) + 오탐 방지(지시대명사)."""

from app.engines.story_engine import STORY_TEMPLATE
from app.engines.validator import (
    BLOCKING_STYLE_RULES, check_rules, third_person_pronoun_hits,
)
from tests.test_story_style import make_draft


def test_third_person_pronoun_detected_on_all_seven_pages():
    """실제로 나왔던 「해님, 달님, 무지개의 다리」 7개 문장을 7쪽 전부 잡는다."""
    texts = [
        "그의 친구 알록이는 빨강색으로 반짝거렸어요.",
        "그는 무지개가 낮에 해님과 함께 있는 것을 알고 있었어요.",
        "그는 구름에게 도움을 청했어요.",
        "그의 몸이 반짝반짝 빛났어요.",
        "그들의 목소리는 하늘을 가득 채웠어요.",
        "그의 머리 위에는 노란 모자가 있었어요.",
        "무지개는 늘 그들의 친구였어요.",
    ]
    draft = make_draft(texts)
    violations = check_rules(draft, "SS-3", [])

    hits = [v for v in violations if v["rule"] == "third_person_pronoun"]
    assert len(hits) == 7, f"7쪽 전부 잡아야 한다: {[v['page_no'] for v in hits]}"
    assert [v["page_no"] for v in hits] == [1, 2, 3, 4, 5, 6, 7]
    assert all(v["severity"] == "major" for v in hits)
    assert all(v["axis"] == "style" for v in hits)
    assert "햇살이 친구" in hits[0]["fix_suggestion"]


def test_demonstrative_usage_not_flagged():
    """지시대명사·접속부사는 자연스러운 한국어이므로 하나도 걸리면 안 된다."""
    texts = [
        "그 모습을 보고 햇살이가 깡충 뛰었어요.",
        "달님이 그 주위를 빙글빙글 돌았어요.",
        "그날의 기억이 아직 남아 있었어요.",
        "그때 구름이 스르륵 흘러갔어요. 그래서 하늘이 열렸어요.",
        "그리고 그런 그곳에서 알록이가 그림을 그렸어요.",
        "햇살이가 문을 잠그는 소리가 들렸어요.",
        "그늘 아래에서 그만 멈췄어요.",
    ]
    draft = make_draft(texts)
    violations = check_rules(draft, "SS-3", [])

    hits = [v for v in violations if v["rule"] == "third_person_pronoun"]
    assert hits == [], f"오탐: {[(v['page_no'], v['detail']) for v in hits]}"


def test_third_person_pronoun_hits_unit():
    """헬퍼 단위 검증 — 따옴표·문장부호·조사 변형은 잡고, 유사 낱말은 안 잡는다."""
    # 따옴표·문장부호가 붙어 있어도 잡는다
    assert third_person_pronoun_hits('"그는 갔어요"') == ["그는"]
    assert third_person_pronoun_hits("그들의,") == ["그들의"]
    assert third_person_pronoun_hits("「그녀의」") == ["그녀의"]
    # 조사 변형
    assert third_person_pronoun_hits("그들에게 그녀는") == ["그들에게", "그녀는"]
    # 등장 순서 유지 + 중복 제거
    assert third_person_pronoun_hits("그는 갔고 그는 왔고 그의 손") == ["그는", "그의"]

    # 오탐 방지 — 단독 '그'(지시관형사)와 '그'로 시작하는 정상 낱말
    for safe in (
        "그", "그녀석", "그들판", "그림자", "그때부터", "그러니까",
        "그렇게", "담그는", "잠그는", "그날", "그때", "그래서",
        "그러자", "그리고", "그런", "그곳", "그거", "그만", "그림", "그늘", "그토록",
    ):
        assert third_person_pronoun_hits(safe) == [], f"오탐: {safe}"


def test_third_person_pronoun_is_blocking():
    """대명사는 재작성으로 반드시 고쳐야 하므로 차단 규칙이다."""
    assert "third_person_pronoun" in BLOCKING_STYLE_RULES


def test_prompt_forbids_third_person_pronoun():
    """프롬프트에 금지 조항·변환 예시·지시대명사 예외가 모두 들어 있다."""
    assert "3인칭 대명사를 쓰지 마세요" in STORY_TEMPLATE
    assert "그의 친구 알록이" in STORY_TEMPLATE
    assert "햇살이 친구 알록이" in STORY_TEMPLATE
    assert "두 친구 목소리가 하늘을 가득 채웠어요" in STORY_TEMPLATE
    # 지시대명사 예외가 분명히 적혀 있어야 한다
    assert "그 모습을 보고" in STORY_TEMPLATE
    assert "지시대명사" in STORY_TEMPLATE
