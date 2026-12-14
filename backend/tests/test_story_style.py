"""그림책 문장 작법 프롬프트·validator 문체 규칙 테스트."""

from app.engines.story_engine import (
    PAGE_PLAN_BY_AGE, STORY_TEMPLATE, StoryDraft, format_page_plan, page_plan_for_age,
)
from app.engines.validator import (
    ABSTRACT_EMOTION_RATIO, BLOCKING_STYLE_RULES, CLICHE_PHRASES, MIN_DIALOGUE_PAGE_RATIO,
    ONOMATOPOEIA, REPEATED_EXPRESSION_MAX, THIN_PAGE_MAX_SENTENCES,
    check_rules, has_dialogue, split_sentences,
)


def make_draft(texts, refrain=""):
    """주어진 페이지 본문으로 StoryDraft를 만든다(문체 외 위반이 섞이지 않게 필수 필드 채움)."""
    pages = []
    for i, text in enumerate(texts, start=1):
        page = {
            "page_no": i,
            "text": text,
            "narrative_beat": "ki",
            "illustration_note": {
                "characters": ["핑핑"],
                "setting": "딸기 언덕",
                "action": "뛴다",
            },
            "emotion_tags": [],
            "child_quote_used": "숨바꼭질" if i == 1 else None,
        }
        pages.append(page)
    return StoryDraft(
        title="테스트 이야기",
        logline="핑핑이의 모험",
        refrain=refrain,
        pages=pages,
        elements_used=[],
    )


def test_prompt_renders_refrain_and_onomatopoeia_rules():
    assert "[그림책 문장 작법" in STORY_TEMPLATE
    assert "후렴(refrain)" in STORY_TEMPLATE
    assert "의성어·의태어는 반드시 행동에 붙여서" in STORY_TEMPLATE
    assert '"refrain"' in STORY_TEMPLATE
    assert "행복했어요" in STORY_TEMPLATE
    assert "주인공은 한 명만" in STORY_TEMPLATE
    assert "메타 표현" in STORY_TEMPLATE


def test_page_plan_renders_age_word_range_and_refrain_count():
    """분량 계획이 PAGE_PLAN_BY_AGE의 정량 목표를 그대로 프롬프트에 실어 보내는지 확인한다.

    수치는 실측에 맞춰 계속 조정되므로 리터럴로 박지 않고 상수에서 끌어온다.
    """
    for age, key in ((3, "early_preschool"), (5, "preschool"), (7, "early_elementary")):
        plan = page_plan_for_age(age)
        assert plan is PAGE_PLAN_BY_AGE[key]

        text = format_page_plan(plan, 6)

        sent_min, sent_max = plan["sentences_per_page"]
        word_min, word_max = plan["word_range"]
        page_min, page_max = plan["words_per_page"]

        assert f"{sent_min}~{sent_max}문장" in text, f"{key}: 페이지당 문장 누락"
        assert f"{page_min}~{page_max}어절" in text, f"{key}: 페이지당 어절 누락"
        assert f"{word_min}~{word_max}어절" in text, f"{key}: 문장당 어절 누락"

        for label in ("페이지당 문장", "페이지당 어절", "문장당 어절", "대사", "후렴", "의성어·의태어"):
            assert label in text, f"{key}: '{label}' 축 누락"

        # 후렴은 채워야 할 할당량이 아니라 권장 상한으로 렌더된다
        refrain_times = plan["refrain_times"]
        assert f"최대 {refrain_times}번까지" in text, f"{key}: 후렴 상한 표기 아님"
        assert f"최소 {refrain_times}번" not in text, f"{key}: 후렴이 할당량으로 렌더됨"
        assert "자연스러운 자리에만" in text

    # 명시 지정 페이지 수가 대사 목표 페이지 수 계산에 반영된다
    plan5 = page_plan_for_age(5)
    text5 = format_page_plan(plan5, 6)
    assert "6페이지" in text5
    assert str(round(6 * plan5["dialogue_ratio"])) in text5


def test_cliche_phrase_is_major():
    draft = make_draft([
        "삐용이는 햇살이와 친구가 되어 더욱 행복했어요.",
        "둘은 서로를 이해하며 더 가까워졌어요.",
    ])
    vs = check_rules(draft, "SS-3", [])
    cliches = [v for v in vs if v["rule"] == "cliche_phrase"]
    assert len(cliches) == 2
    assert all(v["severity"] == "major" for v in cliches)
    assert all(v["axis"] == "style" for v in cliches)
    assert cliches[0]["page_no"] == 1
    assert "몸의 움직임" in cliches[0]["fix_suggestion"]
    assert not any(v["severity"] == "critical" for v in vs)


def test_abstract_emotion_overuse_is_major():
    draft = make_draft(
        [
            "핑핑이는 기뻤어요.",
            "핑핑이는 슬펐어요.",
            "핑핑이는 신났어요.",
            "핑핑이는 딸기를 찾았어요.",
        ],
        refrain="딸기는 어디 있을까요?",
    )
    vs = check_rules(draft, "SS-3", [])
    abstract = [v for v in vs if v["rule"] == "abstract_emotion_overuse"]
    assert len(abstract) == 1
    assert abstract[0]["severity"] == "major"
    assert "emotion_tags" in abstract[0]["fix_suggestion"]


def test_no_onomatopoeia_is_minor():
    draft = make_draft(
        [
            "핑핑이가 언덕에 올랐어요. 딸기는 어디 있을까요?",
            "핑핑이가 풀숲을 헤쳤어요. 딸기는 어디 있을까요?",
            "핑핑이가 나무 뒤를 봤어요. 딸기는 어디 있을까요?",
        ],
        refrain="딸기는 어디 있을까요?",
    )
    vs = check_rules(draft, "SS-3", [])
    v = [item for item in vs if item["rule"] == "no_onomatopoeia"]
    assert len(v) == 1
    assert v[0]["severity"] == "minor"
    assert v[0]["page_no"] is None


def test_refrain_missing_is_minor_but_single_use_is_not_a_defect():
    """refrain 미지정은 minor. 다만 '1번만 썼다'는 더 이상 결함이 아니다(횟수 강제 폐기)."""
    draft_no_refrain = make_draft([
        "핑핑이가 폴짝 뛰었어요.",
        "핑핑이가 쓱 둘러봤어요.",
    ])
    vs_no_refrain = check_rules(draft_no_refrain, "SS-3", [])
    no_refrain = [v for v in vs_no_refrain if v["rule"] == "no_refrain"]
    assert len(no_refrain) == 1
    assert no_refrain[0]["severity"] == "minor"

    draft_single_use = make_draft(
        [
            "핑핑이가 폴짝 뛰었어요. 친구는 어디 있을까?",
            "핑핑이가 쓱 둘러봤어요.",
        ],
        refrain="친구는 어디 있을까?",
    )
    vs_single = check_rules(draft_single_use, "SS-3", [])
    assert [v for v in vs_single if v["rule"] == "refrain_too_few"] == []
    assert [v for v in vs_single if v["rule"] == "refrain_back_to_back"] == []
    assert [v for v in vs_single if v["rule"] == "refrain_page_start"] == []
    assert [v for v in vs_single if v["rule"] == "no_refrain"] == []


def test_refrain_back_to_back_and_page_start_are_flagged():
    """실제 실패 사례 재현 — 후렴이 5·6쪽 연속으로 반복되고 12쪽을 후렴으로 시작하면 잡힌다."""
    refrain = "그래서 무지개가 다리를 놓아줬어요."
    texts = [
        "핑핑이가 아침 숲길을 걸었어요. 새들이 \"안녕!\" 하고 인사했어요. 핑핑이는 두리번두리번 주변을 살폈어요.",
        "핑핑이가 \"여긴 어디지?\" 하고 물었어요. 풀잎이 스르륵 흔들렸어요. 핑핑이는 쓱 고개를 숙였어요.",
        "핑핑이가 냇가 앞에 멈춰 섰어요. 물살이 콸콸 흘렀어요. " + refrain,
        "핑핑이가 다리 아래를 살금살금 지나갔어요. 친구가 \"여기야!\" 하고 외쳤어요. 핑핑이는 깡충깡충 뛰어갔어요.",
        "핑핑이가 둑길 끝에서 걸음을 멈췄어요. 물살이 다시 콸콸 흘렀어요. " + refrain,
        "핑핑이가 바위 앞에서 발끝을 세웠어요. 물보라가 얼굴에 튀었어요. " + refrain,
        "핑핑이가 \"더 가보자!\" 하고 말했어요. 나뭇잎이 부스럭 소리를 냈어요. 핑핑이는 콩콩 뛰었어요.",
        "핑핑이가 \"이쪽이야!\" 하고 손짓했어요. 바람이 스르륵 불었어요. 핑핑이는 앞으로 성큼 나섰어요.",
        "핑핑이가 \"조금만 더!\" 하고 외쳤어요. 물가에 돌멩이가 데굴데굴 굴렀어요. 핑핑이는 폴짝 건넜어요.",
        "핑핑이가 \"함께 가자!\" 하고 말했어요. 새 한 마리가 빙글빙글 돌았어요. 핑핑이는 쓱 앞장섰어요.",
        "핑핑이가 \"거의 다 왔어!\" 하고 외쳤어요. 잔디밭이 반짝반짝 빛났어요. 핑핑이는 두리번두리번 주위를 봤어요.",
        refrain + " 핑핑이가 폴짝 뛰어 건넜어요. 둘이 손을 마주 잡았어요.",
    ]
    draft = make_draft(texts, refrain=refrain)
    vs = check_rules(draft, "SS-3", [])

    back_to_back = [v for v in vs if v["rule"] == "refrain_back_to_back"]
    assert len(back_to_back) == 1
    assert back_to_back[0]["severity"] == "minor"
    assert back_to_back[0]["axis"] == "style"
    assert "5" in back_to_back[0]["detail"] and "6" in back_to_back[0]["detail"]

    page_start = [v for v in vs if v["rule"] == "refrain_page_start"]
    assert len(page_start) == 1
    assert page_start[0]["severity"] == "minor"
    assert "12" in page_start[0]["detail"]

    assert [v for v in vs if v["rule"] == "refrain_too_few"] == []


def test_clean_draft_has_no_style_violations():
    """실측 목표(페이지당 3~4문장·대사 60%·의성어·후렴)를 채운 본문은 위반이 없다."""
    draft = make_draft(
        [
            "핑핑이가 딸기 언덕에서 숨바꼭질을 시작했어요. \"여기 숨을까?\" 하고 속삭였어요. "
            "살금살금 나무 뒤로 숨어들었어요. 친구는 어디 갔을까?",
            "핑핑이가 \"발소리가 들려!\" 하고 외쳤어요. 부스럭 소리가 풀숲에서 났어요. "
            "핑핑이는 두리번두리번 주변을 살폈어요.",
            "핑핑이가 \"이번엔 내가 찾을게!\" 하고 말했어요. 데굴데굴 굴러온 도토리를 집었어요. "
            "친구는 어디 갔을까?",
            "핑핑이가 \"드디어 찾았다!\" 하고 외쳤어요. 폴짝 뛰어 친구 곁으로 갔어요. "
            "둘은 풀밭에 벌러덩 누웠어요.",
        ],
        refrain="친구는 어디 갔을까?",
    )
    vs = check_rules(draft, "SS-3", [])
    style = [v for v in vs if v["axis"] == "style"]
    assert style == []
    assert vs == []


def test_refrain_survives_json_roundtrip():
    draft = StoryDraft.from_llm_json({
        "title": "t",
        "refrain": "딸기는 어디에?",
        "pages": [{"page_no": 1, "text": "x"}],
    })
    assert draft.refrain == "딸기는 어디에?"
    assert draft.to_dict()["refrain"] == "딸기는 어디에?"

    assert StoryDraft.from_llm_json({
        "title": "t",
        "pages": [{"page_no": 1, "text": "x"}],
    }).refrain == ""

    assert StoryDraft.from_llm_json({
        "title": "t",
        "refrain": None,
        "pages": [{"page_no": 1, "text": "x"}],
    }).refrain == ""


def test_thin_pages_is_major():
    """페이지당 2문장 이하가 절반을 넘으면 분량 부족 major."""
    draft = make_draft(
        [
            "\"안녕!\" 핑핑이가 손을 흔들었어요. 친구는 어디 갔을까?",
            "\"기다려!\" 핑핑이가 폴짝 뛰었어요. 친구는 어디 갔을까?",
            "\"찾았다!\" 핑핑이가 웃었어요. 친구는 어디 갔을까?",
        ],
        refrain="친구는 어디 갔을까?",
    )
    vs = check_rules(draft, "SS-3", [])
    thin = [v for v in vs if v["rule"] == "thin_pages"]
    assert len(thin) == 1
    assert thin[0]["severity"] == "major"
    assert thin[0]["axis"] == "style"
    assert "장면을 잘게 쪼개" in thin[0]["fix_suggestion"]
    # 각 페이지가 실제로 THIN_PAGE_MAX_SENTENCES 이하인지 확인
    assert all(len(split_sentences(p["text"])) <= THIN_PAGE_MAX_SENTENCES for p in draft.pages)


def test_insufficient_dialogue_is_major():
    """대사 있는 페이지가 40% 미만이면 major."""
    draft = make_draft(
        [
            "핑핑이가 딸기 언덕에 폴짝 올라섰어요. 바람이 살랑 불었어요. 친구는 어디 갔을까?",
            "핑핑이가 풀숲을 살금살금 헤쳤어요. 잎사귀가 흔들렸어요. 친구는 어디 갔을까?",
            "핑핑이가 바위 뒤를 쓱 들여다봤어요. 아무도 없었어요. 친구는 어디 갔을까?",
            "덤불이 부스럭 흔들렸어요. 두 손이 쑥 나왔어요. 둘은 풀밭에 벌러덩 누웠어요.",
        ],
        refrain="친구는 어디 갔을까?",
    )
    vs = check_rules(draft, "SS-3", [])
    dialogue = [v for v in vs if v["rule"] == "insufficient_dialogue"]
    assert len(dialogue) == 1
    assert dialogue[0]["severity"] == "major"
    assert "입을 열게" in dialogue[0]["fix_suggestion"]
    assert not any(has_dialogue(p["text"]) for p in draft.pages)


def test_constants_are_sane():
    assert len(ONOMATOPOEIA) >= 30
    assert "데굴데굴" in ONOMATOPOEIA
    assert "살금살금" in ONOMATOPOEIA
    assert "행복했어요" in CLICHE_PHRASES
    assert 0 < ABSTRACT_EMOTION_RATIO <= 1


def test_abstract_emotion_detects_present_tense_in_dialogue():
    """큰따옴표 안 대사의 현재형·감탄형 감정어(기뻐요/즐거워/소중해요)도 잡혀야 한다.

    실제 생성본 「무지개 다리 위의 친구들」 8·9·10쪽을 그대로 픽스처로 썼다.
    옛 사전(과거형 어간 위주)은 이 셋 중 '소중'을 아예 몰랐고 측정에서 0으로 나왔다.
    """
    draft = make_draft(
        [
            '해님과 달님은 친구들이 노는 모습을 보며 미소를 지었어요. "이렇게 모두가 함께하니 정말 기뻐요." 달님이 살며시 속삭였어요.',
            '구름이들도 무지개 다리 위로 살랑살랑 올라와 춤을 췄어요. "이렇게 춤추니 정말 즐거워!" 알록이가 외쳤어요.',
            '해님과 달님은 서로를 만날 수 있게 되었어요. "우리가 함께한 이 다리, 정말 소중해요." 달님이 말했어요.',
            "알록이가 하늘에 무지개 다리를 놓았어요. 해님이 그 다리를 건너갔어요.",
        ],
        refrain="딸기는 어디에도 없었어요.",
    )
    vs = check_rules(draft, "SS-3", [])
    abstract = [v for v in vs if v["rule"] == "abstract_emotion_overuse"]
    assert len(abstract) == 1
    assert abstract[0]["severity"] == "major"
    assert "기뻐" in abstract[0]["detail"]
    assert "즐거" in abstract[0]["detail"]
    assert "소중" in abstract[0]["detail"]


def test_abstract_emotion_allows_one_page():
    """12쪽 중 1쪽에만 감정어가 있으면 아직 위반이 아니다(상한 1.8쪽)."""
    texts = ['아기가 정말 기뻐요.'] + [
        "아기가 방에서 블록을 쌓고 있었어요. 창밖으로 햇살이 길게 들어왔어요. 고양이가 창틀에 앉아 눈을 감았어요."
    ] * 11
    draft = make_draft(texts, refrain="딸기는 어디에도 없었어요.")
    vs = check_rules(draft, "SS-3", [])
    assert not [v for v in vs if v["rule"] == "abstract_emotion_overuse"]


REPEATED_LAUGH_PAGES = [
    '핑핑이와 용동이, 삐용이가 무지개 위로 우당탕 뛰어올랐어요. "무지개 위에서 깔깔깔!"',
    '알록이는 무지개 위에서 친구들과 함께 빙글빙글 돌았어요. "무지개 위에서 깔깔깔!"',
    "해님과 달님은 손을 잡고 빙글빙글 돌기 시작했어요. 무지개 위에서 깔깔깔!",
    "모두가 무지개 위에서 깔깔깔 웃으며 놀았어요. 밤하늘에 별도 반짝였어요.",
    '알록이는 다시 하늘에 무지개를 펼치며 웃었어요. "무지개 위에서 깔깔깔!"',
]


def test_repeated_expression_overuse_catches_laughter():
    """같은 웃음소리가 임계를 넘으면 지적은 하되 재작성은 강제하지 않는다(minor·비차단).

    임계(REPEATED_EXPRESSION_MAX)는 실측 근거가 없어 느슨한 쪽으로 두었다.
    """
    # 이 픽스처는 쪽마다 '깔깔'이 한 번씩 나오므로 쪽수 = 반복 횟수
    assert len(REPEATED_LAUGH_PAGES) > REPEATED_EXPRESSION_MAX
    draft = make_draft(REPEATED_LAUGH_PAGES, refrain="딸기는 어디에도 없었어요.")
    vs = check_rules(draft, "SS-3", [])
    repeated = [v for v in vs if v["rule"] == "repeated_expression_overuse"]
    assert len(repeated) == 1
    assert repeated[0]["severity"] == "minor"
    assert "깔깔" in repeated[0]["detail"]
    assert "repeated_expression_overuse" not in BLOCKING_STYLE_RULES


def test_emotional_refrain_is_major():
    """웃음소리를 후렴으로 삼으면 책 전체 감정이 한 마디로 고정되므로 major."""
    draft = make_draft(REPEATED_LAUGH_PAGES, refrain="무지개 위에서 깔깔깔!")
    vs = check_rules(draft, "SS-3", [])
    emotional = [v for v in vs if v["rule"] == "emotional_refrain"]
    assert len(emotional) == 1
    assert emotional[0]["severity"] == "major"
    assert "깔깔" in emotional[0]["detail"]


def test_emotional_refrain_still_blocks_real_book_39eaf1bb():
    """완화되면 안 되는 규칙 — 실제 책 39eaf1bb 재현.

    후렴 "무지개 위에서 깔깔깔!"이 4·5·7·8·11쪽에 5번(4·5쪽 연속) 나왔다.
    낱개 의성어 규칙을 풀어도 이 '문장 통째 반복'은 계속 차단돼야 한다.
    """
    pages = [
        "숲속에 작은 집이 있었어요. 핑핑이가 살고 있었어요. 매일 아침 밖으로 나가곤 했어요.",
        "새들이 노래를 부르고 있었어요. 햇빛이 따스하게 내려왔어요. 날씨가 참 맑았어요.",
        "구름이 동동 떠다니고 있었어요. 바람이 부드럽게 불어왔어요. 나비들이 꽃을 찾아다녔어요.",
        "핑핑이가 무지개 다리로 폴짝 뛰어올랐어요. 발밑이 말랑말랑 흔들렸어요. 무지개 위에서 깔깔깔!",
        "구름 위를 걸어 다니며 주변을 둘러봤어요. 하늘 위가 넓게 펼쳐져 있었어요. 무지개 위에서 깔깔깔!",
        "별들이 하나둘 돋아나기 시작했어요. 달이 떠올랐어요. 하늘이 어두워졌어요.",
        "산 위에서 무지개를 바라봤어요. 숲이 초록색으로 물들어 있었어요. 무지개 위에서 깔깔깔!",
        "강물이 흐르는 소리가 들렸어요. 개구리들이 울음을 냈어요. 무지개 위에서 깔깔깔!",
        "밤하늘에 별이 많이 떴어요. 이슬이 풀 위에 맺혀 있었어요. 반딧불이 날아다니고 있었어요.",
        "옛날 이야기를 떠올리며 걸었어요. 숲속이 깊고 조용했어요. 달빛이 길을 밝혀 주었어요.",
        "무지개는 어디에도 없었어요. 핑핑이가 집으로 돌아갔어요. 무지개 위에서 깔깔깔!",
        "내일도 다시 만날 수 있겠다고 생각했어요. 핑핑이는 걸음을 멈추지 않았어요. 밤하늘이 별로 가득 찼어요.",
    ]
    draft = make_draft(pages, refrain="무지개 위에서 깔깔깔!")
    vs = check_rules(draft, "SS-3", [])
    emotional = [v for v in vs if v["rule"] == "emotional_refrain"]
    assert len(emotional) == 1
    assert emotional[0]["severity"] == "major"
    assert "emotional_refrain" in BLOCKING_STYLE_RULES


def test_same_onomatopoeia_and_inflections_do_not_block():
    """같은 의성어의 반복·활용형은 결함이 아니다. 실제 그림책도 그렇게 쓴다.

    반짝반짝 / 반짝이며 / 반짝였어요가 섞여 나와도 재작성 강제 대상이 아니어야 한다.
    """
    pages = [
        "구슬이 반짝반짝 굴러다녔어요. 해가 산 위에서 반짝이며 따뜻하게 빛을 냈어요. 강물도 그 아래에서 물결을 이루며 나란히 반짝였어요. 이슬이 풀잎마다 아침마다 고르게 맺혀 있었어요.",
        "\"저기 좀 봐요!\" 핑핑이가 창밖을 손끝으로 가리켰어요. 눈송이가 바람 사이로 살금살금 내려앉았어요. 밤하늘이 높이에서 반짝반짝 빛났어요. 유리창도 옆에서 덩달아 반짝였어요.",
        "\"저것도 보여요?\" 친구가 조용히 되물었어요. 구름이 천천히 흘러가며 넓은 하늘을 채웠어요. 그 사이로 별빛이 멀리서 반짝이며 새어 나왔어요. 마당의 등불도 저녁에 함께 켜졌어요.",
        "\"이 돌이 마음에 들어요.\" 핑핑이가 낮게 말했어요. 땅 위로 구슬들이 길을 따라 데굴데굴 굴러갔어요. 그것들이 발밑에서 반짝이며 천천히 지나갔어요. 친구가 그중 하나를 곧바로 주워 들었어요.",
        "눈이 아침에 톡톡 떨어져 쌓였어요. 지붕이 새벽부터 하얗게 덮였어요. 아침 이슬이 햇빛을 받아 맑게 반짝였어요. 마을 길이 멀리까지 환하게 드러났어요.",
        "\"이것 봤어요?\" 핑핑이가 창가에서 물었어요. \"네, 봤어요!\" 대답이 바로 돌아왔어요. 둘은 냇가 돌 위를 물가에서 사뿐사뿐 밟고 다녔어요. 물살이 그 옆에서 반짝반짝 흘러갔어요.",
        "핑핑이가 마루를 세게 쿵쿵 밟으며 달렸어요. 창가에 놓인 유리병이 위에서 흔들렸어요. 병 속 구슬이 안에서 반짝이며 자리를 바꿨어요. 창밖 강가에서도 물빛이 저녁에 반짝였어요.",
        "\"저게 뭐예요?\" 핑핑이가 손가락으로 가리켰어요. \"나도 잘 모르겠어요.\" 친구가 대답했어요. 맑은 구슬이 여기저기 흩어져 있었어요. 햇빛을 받은 구슬들이 반짝반짝 빛났어요.",
        "냇물에서 멀리서 첨벙 소리가 났어요. 물결이 바깥으로 넓게 퍼져 나갔어요. 수면이 햇살 아래 잔잔하게 반짝이며 일렁였어요. 갈대가 바람에 옆으로 천천히 기울었어요.",
        "\"여기 앉아 봐요.\" 핑핑이가 옆자리를 내주었어요. \"고맙습니다!\" 친구가 미소 지으며 천천히 앉았어요. 멀리서 기타 소리가 밤길에 잔잔하게 들려왔어요. 강 건너 불빛이 물가에서 반짝였어요.",
        "둘은 밤하늘을 보며 언덕길을 함께 걸었어요. 별들이 머리 위에 무수히 떠 있었어요. 달빛이 발밑 길을 부드럽게 밝혀 주었어요. 나뭇잎 사이로 별빛이 가늘게 반짝이며 흘러내렸어요.",
        "\"마지막으로 한 번 더 봐요.\" 핑핑이가 제안했어요. \"그래요, 그러면 되겠네요!\" 친구가 답했어요. 등불이 조용히 흔들리며 불을 밝혔어요. 언덕 아래 마을이 반짝반짝 빛났어요.",
    ]
    draft = make_draft(pages, refrain="딸기는 어디에도 없었어요.")
    vs = check_rules(draft, "SS-3", [])
    repeated = [v for v in vs if v["rule"] == "repeated_expression_overuse"]
    for v in repeated:
        assert v["severity"] == "minor"
    assert "repeated_expression_overuse" not in BLOCKING_STYLE_RULES
    blocking = [v for v in vs if v["rule"] in BLOCKING_STYLE_RULES]
    assert blocking == [], f"차단 규칙에 걸렸다: {[v['rule'] for v in blocking]}"


def test_reduplicated_onomatopoeia_counted_once():
    """첩어 '폴짝폴짝' 한 번은 '폴짝' 1회로 세어야 한다.

    예전에는 메뉴판에 '폴짝'만 있어 첩어가 2회로 세어졌고, 그만큼 임계를 빨리 넘겼다.
    """
    pages = [
        "토끼가 폴짝폴짝 뛰어갔어요. 길가의 꽃들이 바람에 흔들렸어요. 작은 새가 나무 위에서 노래했어요.",
        "다람쥐가 폴짝폴짝 나무 사이를 건넜어요. 햇살이 숲속에 내려앉았어요. 시냇물이 돌멩이 사이로 흘렀어요.",
        "강아지가 폴짝폴짝 주인을 따라갔어요. 구름이 하늘에 떠 있었어요. 나뭇잎이 소리를 냈어요.",
    ]
    draft = make_draft(pages, refrain="딸기는 어디에도 없었어요.")
    vs = check_rules(draft, "SS-3", [])
    repeated = [v for v in vs if v["rule"] == "repeated_expression_overuse"]
    # 실제 '폴짝폴짝' 3회는 임계 이하라 위반이 아니다.
    # 옛 계수 방식이면 '폴짝' 6회로 세어져 위반이 났을 것이다.
    assert 3 <= REPEATED_EXPRESSION_MAX
    assert repeated == []
