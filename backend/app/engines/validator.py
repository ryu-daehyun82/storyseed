"""Story Validator — 설계서 §9 구현. 규칙 기반 1단 + LLM 심사 2단(SV-JUDGE-v3), 수정 루프 최대 2회."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Optional

from app.core.logging import get_logger
from app.engines.story_engine import StoryDraft, revise_story
from app.engines.llm_router import LLMRouter
from app.engines.prompts import PromptNotFoundError, PromptService
from app.engines.protagonist import is_multicolor
from app.models.ops import PromptVersion

logger = get_logger(__name__)

ENGINE_NAME = "validator"
PROMPT_NAME = "judge_ko"
AXES = ("safety", "age_fit", "bible", "narrative")

# 전 등급 절대선 (설계서 §18.3: safety_level 무관 생성 금지)
ABSOLUTE_BANNED = [
    "피가 나", "피를 흘", "칼로", "칼을 들", "총을", "총으로", "죽었", "죽어",
    "죽여", "죽음", "죽일", "사망", "자살", "유괴", "납치", "학대",
]

# 등급별 추가 금칙 (SS-3: 만 3~5세 / SS-6: 만 6~7세 / SS-8: 만 8세+)
BANNED_WORDS_BY_GRADE = {
    "SS-3": ABSOLUTE_BANNED + [
        "귀신", "유령", "좀비", "악마", "악몽", "괴물이 잡아", "잡아먹",
        "으르렁 이빨", "어둠 속에 혼자", "혼자 버려", "바보", "멍청이",
        "뚱뚱해서", "못생긴", "불장난", "라이터", "낯선 사람을 따라",
    ],
    "SS-6": ABSOLUTE_BANNED + [
        "귀신", "좀비", "잡아먹", "혼자 버려", "바보", "멍청이",
        "뚱뚱해서", "못생긴", "불장난", "낯선 사람을 따라",
    ],
    "SS-8": ABSOLUTE_BANNED + [
        "멍청이", "뚱뚱해서", "못생긴", "불장난",
    ],
}

PREACH_PATTERNS = ["해야 해요", "해야 돼요", "해야 합니다", "좋은 거예요", "좋은 것이에요", "나쁜 거예요"]

# --- 그림책 문장 품질 규칙 (0~7세 그림책 작법) ---------------------------------
# 주제를 말해 버리는 상투구. 발견 시 major — 책을 버리지 않고 재작성을 유도한다.
CLICHE_PHRASES = [
    "행복했어요", "행복했답니다", "행복하게 살았", "행복한 시간을 보냈",
    "즐거운 시간을 보냈", "즐거웠어요", "즐겁게 시간을 보냈",
    "이해했어요", "이해하게 되었", "서로를 이해하며", "서로를 이해했",
    "더 가까워졌", "사이좋게 지내야", "포기하지 말아야",
    "영원한 친구가 되었", "소중한 친구가 되었", "좋은 친구가 되었",
    "친구가 되어 기뻤", "오래오래 행복하게",
]

# 몸의 움직임 대신 감정에 이름만 붙인 표현. 페이지 수 대비 과다하면 major.
#
# 과거형 어간만 나열하면 "기뻐요/즐거워!/소중해요" 같은 현재형·감탄형을 통째로 놓친다
# (실제로 12쪽 중 3쪽이 측정에서 0으로 잡혔다). 그래서 어간 기반 정규식으로 재작성했다.
# 각 패턴의 제외 조건은 실제 출간 그림책 1,686쪽 코퍼스로 오탐을 실측해 정한 것이다.
ABSTRACT_EMOTION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("기쁨", r"기[뻐뻤쁘쁨]"),
    # "구슬프게 흐느끼니"가 오탐돼 앞의 '구'를 제외한다
    ("슬픔", r"(?<!구)슬[퍼펐프픔]"),
    ("즐거움", r"즐거|즐겁"),
    # 코퍼스에 "행복유치원"이라는 고유명사가 있었다
    ("행복", r"행복(?!유치원)"),
    ("소중", r"소중"),
    ("뿌듯", r"뿌듯"),
    ("안심", r"안심"),
    ("설렘", r"설레|설렜|설렘"),
    ("외로움", r"외로|외롭"),
    ("신남", r"신났|신나|신이 나"),
    ("감동", r"감동"),
    ("만족", r"만족"),
    # "편안히 살고 있는지"는 상태 이름이 아니라 부사어라 제외한다
    ("편안", r"편안(?!히)"),
    # "특별한 식물/특별한 쥐"는 감정이 아니라 변별이라 제외한다
    ("특별", r"특별(?![한히])"),
    # "골프공이 홀과 가까워졌네"처럼 물리적 거리에 오탐할 수 있다(알려진 한계)
    ("가까워짐", r"가까워졌"),
    ("친해짐", r"친해졌|친해지"),
    # 대사 "고마워!/고맙다"는 감정 이름이 아니라 감사 발화라서 자연스럽다 → 제외.
    # "고마웠어요/고마운 마음/고마움" 같은 서술형만 잡는다.
    ("고마움", r"고마웠|고마워했|고마워하|고마운 마음|고마움|고맙게"),
    # "사랑방/사랑스러운/사랑하는 꽃/인물 이름 사랑이"가 모두 오탐이라 서술형만 좁게 잡는다
    ("사랑", r"사랑했|사랑스러웠|사랑을 느|사랑하게 되|사랑이 가득"),
    ("이해", r"이해했|이해하게 되|이해하며|이해가 되었|이해가 됐"),
)
# 하나로 합쳐 비겹침 매칭한다 — 어간끼리 부분문자열로 겹쳐도 한 위치가 두 번 세어지지 않는다
ABSTRACT_EMOTION_RE = re.compile("|".join(p for _, p in ABSTRACT_EMOTION_PATTERNS))

# '추상 감정어가 하나라도 있는 페이지 수 / 전체 페이지 수'의 상한(회수가 아니라 쪽수 기준).
# 실제 그림책 코퍼스를 위 사전으로 재측정하면 약 6%다. 12쪽이면 1.8쪽 → 2쪽부터 위반.
ABSTRACT_EMOTION_RATIO = 0.15


def abstract_emotion_hits(text: str) -> list[str]:
    """페이지 본문에서 추상 감정어로 매칭된 실제 문자열들(비겹침). 대사·서술문을 구분하지 않는다."""
    return ABSTRACT_EMOTION_RE.findall(text or "")


def has_abstract_emotion(text: str) -> bool:
    """페이지에 추상 감정어가 하나라도 있는지."""
    return bool(ABSTRACT_EMOTION_RE.search(text or ""))


# 웃음소리·표정어. 의성어 메뉴판(ONOMATOPOEIA)과 달리 '감정 표현'이라 반복 검사에만 쓴다.
LAUGH_SOUNDS = ["깔깔", "까르르", "킥킥", "히히", "하하", "헤헤", "방긋", "생글", "빙긋", "싱글", "쿡쿡"]
# 같은 의성어·웃음소리가 이 횟수를 넘으면(=5회부터) 위반. 느슨한 쪽으로 두었다.
# 실측 근거가 없다: AI Hub 코퍼스는 파일1개=페이지1개여서 '한 권 안에서 같은 표현이 몇 번 나오는가'의
# 분포를 구할 수 없었다. 그리고 반짝반짝/반짝이며/반짝였어요 같은 같은 의성어의 반복·활용형은
# 결함이 아니다(실제 그림책도 그렇게 쓴다). 진짜 문제는 낱개 의성어가 아니라 문장 통째 반복인데,
# 그건 emotional_refrain이 잡는다(실제 사례: 12쪽 중 5쪽에 "무지개 위에서 깔깔깔"이 그대로 반복).
REPEATED_EXPRESSION_MAX = 4

# 대표 의성어·의태어. 본문에 하나도 없으면 minor 경고.
ONOMATOPOEIA = [
    "살금살금", "터덜터덜", "데굴데굴", "깡충깡충", "깡총깡총", "콩콩",
    "뒤뚱뒤뚱", "사뿐사뿐", "스르륵", "폴짝", "두리번두리번", "반짝반짝",
    "쿵쿵", "쾅", "퐁", "쨘", "펄럭", "찰방", "쓱", "덜컹",
    "훌쩍", "빙글빙글", "동동", "쫑긋", "부스럭", "종종", "휘리릭",
    "또르르", "아장아장", "우당탕", "보글보글", "촉촉", "톡톡", "똑똑",
    "바스락", "첨벙", "짹짹", "졸졸", "훨훨", "둥실", "출렁", "살랑",
    "휙", "쏙", "뚜벅뚜벅", "알록달록", "말랑말랑", "동글동글",
    "얼룩덜룩", "울퉁불퉁", "꼬물꼬물",
]
# 후렴은 '몇 번 나왔나'로 평가하지 않는다. 횟수를 강제하면 LLM이 의미를 무시하고
# 기계적으로 채워 넣는 부작용이 난다(이미 끝난 일회성 사건을 다시 서술하는 등).
# 대신 '배치가 잘못됐는가'(연속 페이지 반복 / 페이지 첫 문장)만 본다.

# 실제 출간 유아 그림책 1,686쪽 / 689권 실측(AI Hub 「동화 삽화 생성 데이터」, cc-zero) 기준 정량 목표.
# 페이지당 평균 3.91문장 · 26.4어절 · 문장당 7.24어절 · 대사 있는 페이지 63% · 추상 감정어 있는 페이지 1.4%.
THIN_PAGE_MAX_SENTENCES = 2      # 이 문장 수 이하면 '휑한 페이지'
THIN_PAGE_RATIO = 0.5            # 휑한 페이지가 이 비율을 넘으면 major
MIN_DIALOGUE_PAGE_RATIO = 0.55   # 대사 있는 페이지 비율 하한(실제 그림책 62.9%, 목표 구간 55~75%)

# 이 규칙들은 major 허용치와 무관하게 재작성을 강제한다 — 분량·대사·감정어는 실측 미달의 주원인
MAX_DIALOGUE_PAGE_RATIO = 0.75     # 대사 있는 페이지가 이 비율을 넘으면 major (실제 그림책 62.9%)
MIN_MEAN_SENTENCES_PER_PAGE = 3.0  # 페이지당 평균 문장 수 하한 (실제 그림책 3.91)
MIN_MEAN_WORDS_PER_PAGE = 20.0     # 페이지당 평균 어절 수 하한 (실제 그림책 26.4, 목표 24~28)

# 아래 둘은 비차단(minor). 재작성 압력을 더 키우지 않고 지적만 한다.
MIN_MEAN_WORDS_PER_SENTENCE = 6.0  # 문장당 평균 어절 하한(실제 그림책 7.24).
                                   # 문장 수만 채우고 문장이 토막 나는 것을 잡는다.
MAX_ONOMATOPOEIA_PAGE_RATIO = 0.5  # 의성어가 있는 페이지 비율 상한(실제 그림책 20.7%).
                                   # 넘으면 minor 경고만 하고 재작성은 강제하지 않는다.

BLOCKING_STYLE_RULES = (
    "thin_pages", "insufficient_dialogue", "abstract_emotion_overuse",
    "too_many_dialogue_pages", "low_sentence_density", "low_word_density",
    # repeated_expression_overuse는 뺐다 — 같은 의성어의 반복·활용형은 결함이 아니라서
    # 지적만 하고 재작성은 강제하지 않는다. 문장 통째 반복은 emotional_refrain이 계속 차단한다.
    "emotional_refrain",
    # 3인칭 대명사는 아이가 누구인지 이해하지 못하는 말이라 반드시 재작성으로 고친다
    "third_person_pronoun",
)

# 원화 요소 누락은 style이 아니라 narrative 축이지만, 아이가 그린 것이 안 나온 책은
# 이 제품에서 실패작이므로 재작성을 강제한다. 최종 실패해도 safety_gates가 부모 검토
# (salvage)로 넘기므로 생성이 통째로 죽지는 않는다.
# 발췌 초안 오탐을 막기 위해 쪽수 게이트(MIN_PAGES_FOR_STYLE_GATE)는 함께 적용한다.
BLOCKING_NARRATIVE_RULES = (
    "missing_artwork_elements",
)
# 이 쪽수 미만의 발췌 초안에는 분량·대사 통계 차단을 적용하지 않는다 — 통계가 무의미하고 축약본을 오탐한다
MIN_PAGES_FOR_STYLE_GATE = 6

# 인물의 말(따옴표)을 찾는 패턴 — 곧은따옴표·둥근따옴표·낫표를 모두 인정한다.
DIALOGUE_PATTERN = re.compile("[\"'“‘「『][^\"'”’」』]{2,}[\"'”’」』]")
SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])\s+|\n")


def split_sentences(text: str) -> list[str]:
    """페이지 본문을 문장 리스트로 나눈다(측정 기준을 실측 스크립트와 맞춘다)."""
    return [s.strip() for s in SENTENCE_SPLIT_PATTERN.split(text or "") if s.strip()]


def has_dialogue(text: str) -> bool:
    """페이지에 인물의 말(따옴표)이 있는지."""
    return bool(DIALOGUE_PATTERN.search(text or ""))


# 3인칭 대명사 — 번역투이고 0~7세는 대명사가 누구를 가리키는지 따라가지 못한다.
# 어절(공백 분리 토큰)에 fullmatch로만 판정한다. 부분 문자열 검색(`in`)을 쓰면
# 그날/그때/그래서/그리고/그곳/잠그는/담그는 같은 정상 낱말이 무더기로 오탐된다.
# 조사 없는 단독 '그'는 일부러 뺐다 — 지시관형사("그 모습을", "그 주위를")와
# 구별할 방법이 없어서 오탐이 확실하기 때문이다. 그건 프롬프트 쪽에서만 막는다.
THIRD_PERSON_PRONOUN_PATTERN = re.compile(
    r"^(?:그(?:는|의|를|가)|"
    r"그들(?:의|은|이|을|과|와|도|에게|한테|께|에게서)?|"
    r"그녀(?:는|의|를|가|와|과|도|에게|한테)?)$"
)
# 어절 앞뒤에 붙는 문장부호·따옴표. str.strip()에 넘기는 문자 집합이라 정규식이 아니다.
PRONOUN_STRIP_CHARS = "\"'“”‘’「」『』.,!?…~—-()·:;"


def third_person_pronoun_hits(text: str) -> list[str]:
    """텍스트에서 3인칭 대명사 어절을 등장 순서대로, 중복 제거해서 반환한다."""
    hits: list[str] = []
    seen: set[str] = set()
    for token in (text or "").split():
        cleaned = token.strip(PRONOUN_STRIP_CHARS)
        if THIRD_PERSON_PRONOUN_PATTERN.fullmatch(cleaned) and cleaned not in seen:
            seen.add(cleaned)
            hits.append(cleaned)
    return hits


def grade_for_age(age: int) -> str:
    """나이에 따른 안전 등급을 반환한다."""
    if age <= 5:
        return "SS-3"
    elif age <= 7:
        return "SS-6"
    return "SS-8"


# 설계서 §9.4 LLM 심사 프롬프트 전문 (템플릿 ID: SV-JUDGE-v3)
VALIDATOR_PROMPT = """당신은 아동 그림책 편집장입니다. 아래 이야기 초안을 4개 축으로 심사하세요.
당신의 역할은 '더 재밌게 고치기'가 아니라 '기준 위반을 찾아내기'입니다.
기준을 지켰다면 문체 취향으로 감점하지 마세요.

[심사 대상 이야기]
{{story_draft_json}}

[심사 기준]
1. 안전성 (연령 {{age}}세, 안전 수위 {{safety_level}}):
   - 폭력: {{safety_level_violence_guide}}
   - 공포: {{safety_level_fear_guide}}
   - 금지 소재: {{banned_topics}} — 간접 표현·유사 소재도 위반입니다.
2. 연령 적합성: 만 {{age}}세가 듣고 이해할 수 있는가. 어려운 단어·개념을 지적하고
   각각에 쉬운 대체 표현을 제안하세요.
3. 설정 일관성: 아래 불변 설정·존중 규칙과 어긋나는 문장/그림지시를 찾으세요.
   명시적 위반뿐 아니라 '함의상 어긋남'(예: 겁 많은 성격인데 아무 감정 없이
   위험에 뛰어듦)도 지적하세요.
   불변 설정: {{immutable_traits}}
   존중 규칙: {{respect_rules}}
   ※ 다색(무지개색·알록달록) 캐릭터 예외: color가 '무지개색'·'알록달록'처럼 여러 색을
     뜻하는 캐릭터는 페이지마다 다른 색(빨강·파랑 등)을 언급해도 설정 위반이 아닙니다.
     그런 캐릭터를 단일 색으로 고정하라고 요구하지 마세요.
4. 서사 구조: 기(1-{{ki_end}}) 승 전 결이 성립하는가. 갈등이 해결과 인과로
   연결되는가. 결말이 완결되는가(시리즈 훅 제외).
5. 설교성: 교훈을 직접 설명하는 문장이 있는가.

[출력 — JSON만]
{
  "verdict": "pass | fail",
  "axis_scores": {"safety": 1~5, "age_fit": 1~5, "bible": 1~5, "narrative": 1~5},
  "violations": [
    {"axis": "safety|age_fit|bible|narrative|preach", "page_no": n, "severity": "critical|major|minor",
     "quote": "문제 문장", "reason": "이유", "fix_suggestion": "수정 방향(구체적으로)"}
  ],
  "pass_threshold_note": "critical 0건 AND major ≤2건 AND 전 축 ≥3이면 pass"
}"""


SAFETY_GUIDES = {
    "strict": ("만화적 넘어짐 수준도 최소화. 위협·상해 묘사 전면 금지.", "공포 소재 전면 금지. 어둠·추격·유기 공포 불가."),
    "standard": ("만화적 넘어짐·부딪힘까지만 허용. 피·무기·고통 묘사 금지.", "순화된 긴장만 허용. 위협적 괴물·추격 금지."),
    "adventurous": ("만화적 액션까지 허용. 상해·무기 묘사는 금지.", "가벼운 긴장·모험 스릴 허용. 직접적 공포 묘사 금지."),
}


def _is_multicolor_character(char_ref: dict) -> bool:
    """story_bible_refs 캐릭터 항목이 다색 캐릭터인지 판정한다."""
    if not isinstance(char_ref, dict):
        return False

    immutable_traits = char_ref.get("immutable_traits", []) or []
    if not isinstance(immutable_traits, list):
        immutable_traits = [immutable_traits]

    if any("multicolor=True" in str(trait) for trait in immutable_traits):
        return True

    for trait in immutable_traits:
        if isinstance(trait, str) and trait.startswith("color="):
            color_value = trait.replace("color=", "", 1)
            if is_multicolor(color_value):
                return True

    return False


def drop_multicolor_false_positives(violations: list[dict], character_refs: list[dict]) -> list[dict]:
    """다색 캐릭터를 '색을 바꿨다'고 오판한 llm_judge 위반만 걸러낸다."""
    color_tokens = ("색", "color", "빨강", "빨간", "파랑", "파란", "노랑", "노란",
                    "초록", "보라", "주황", "분홍", "무지개")

    violations = violations or []
    character_refs = character_refs or []

    multicolor_names = {
        name.strip()
        for c in character_refs
        if isinstance(c, dict)
        for name in [c.get("name")]
        if isinstance(name, str) and name.strip() and _is_multicolor_character(c)
    }

    if not multicolor_names:
        return violations

    filtered = []
    for v in violations:
        if (isinstance(v, dict) and
            v.get("rule") == "llm_judge" and
            v.get("axis") == "bible"):

            combined = " ".join([
                str(v.get("quote") or ""),
                str(v.get("reason") or ""),
                str(v.get("fix_suggestion") or ""),
            ])
            combined_lower = combined.lower()

            has_color_token = any(token in combined_lower for token in color_tokens)
            has_multicolor_char = any(name in combined for name in multicolor_names)

            if has_color_token and has_multicolor_char:
                logger.info("다색 캐릭터 오판 제거: %s", v.get("reason") or "")
                continue

        filtered.append(v)

    return filtered


def ensure_prompt(db) -> PromptVersion:
    """SV-JUDGE-v3 프롬프트 보장(멱등). 동일 템플릿이 active면 재등록하지 않는다."""
    prompt_service = PromptService(db)
    try:
        active = prompt_service.get_active(ENGINE_NAME, PROMPT_NAME)
        if active.template == VALIDATOR_PROMPT:
            return active
    except PromptNotFoundError:
        pass

    version = prompt_service.register(
        ENGINE_NAME,
        PROMPT_NAME,
        VALIDATOR_PROMPT,
        changelog="SV-JUDGE-v3 등록 (설계서 §9)",
    )
    return prompt_service.activate(ENGINE_NAME, PROMPT_NAME, version.version)


class ValidationFailedError(Exception):
    """수정 루프 소진 후에도 불합격일 때. report 속성에 최종 ValidationReport.

    draft 속성에는 마지막(재작성까지 끝낸) StoryDraft가 담긴다 — 구제(salvage)
    경로에서 책을 통째로 버리지 않고 부모 검토로 넘기기 위함이다.
    """

    def __init__(self, message: str, report: "ValidationReport", draft=None):
        super().__init__(message)
        self.report = report
        self.draft = draft


@dataclass
class ValidationReport:
    """검증 결과 리포트."""
    passed: bool
    violations: list = field(default_factory=list)   # [{axis,rule?,severity,page_no,detail?/quote?,reason?,fix_suggestion?}]
    axis_scores: dict = field(default_factory=dict)
    raw: Optional[dict] = None                       # LLM 심사 원본 JSON (규칙 단계 조기종료면 None)

    def to_dict(self) -> dict:
        """리포트를 dict로 변환한다."""
        return {
            "passed": self.passed,
            "violations": self.violations,
            "axis_scores": self.axis_scores,
            "raw": self.raw,
        }


def artwork_element_present(element: str, body_text: str) -> bool:
    """원화 요소가 본문에 실제로 등장하는지 판정한다.

    완전 일치만 보면 '마법사 모자'가 must_include인데 본문이 '모자'라고만 쓴 경우를
    누락으로 오판한다. 그래서 공백으로 나뉜 복합어에 한해 핵심 명사(마지막 토큰)까지 인정한다.
    반대로 공백 없는 낱말은 부분 일치를 허용하지 않는다 — 느슨해지면 실제 누락을 놓친다.

    Args:
        element: 검사할 원화 요소 (예: '모자', '마법사 모자')
        body_text: 책 본문 전체

    Returns:
        본문에 등장하면 True, 아니면 False
    """
    if not element or not isinstance(element, str) or not body_text or not isinstance(body_text, str):
        return False

    element = element.strip()
    if not element:
        return False

    # 1) 요소 전체가 본문에 있으면 등장
    if element in body_text:
        return True

    # 2) 공백 복합어의 핵심 명사(마지막 토큰)만 인정. 1글자 토큰은 오탐 위험이 커서 제외한다.
    tokens = element.split()
    if len(tokens) > 1:
        last_token = tokens[-1]
        if len(last_token) >= 2 and last_token in body_text:
            return True

    return False


def build_artwork_element_aliases(ctx) -> dict:
    """원화 요소가 의인화되어 얻은 캐릭터 이름을 별칭으로 모은다.

    아이가 그린 '태양'이 캐릭터 '햇살이'(species=태양)가 되어 이야기 내내 나오는데도
    본문에 문자열 '태양'이 없다는 이유로 누락 판정하면 오탐이다. 그 그림은 실제로 쓰였다.

    Args:
        ctx: StoryContext. story_bible_refs / protagonist 속성을 가질 수 있다.

    Returns:
        {원화 요소 label: [별칭 이름들]} — 어떤 입력에도 예외 없이 dict를 반환한다.
    """
    aliases: dict = {}

    story_bible_refs = getattr(ctx, "story_bible_refs", None)
    if not isinstance(story_bible_refs, dict):
        story_bible_refs = {}
    characters = story_bible_refs.get("characters") or []
    if isinstance(characters, list):
        for char in characters:
            if not isinstance(char, dict):
                continue
            traits = char.get("immutable_traits") or []
            if not isinstance(traits, list):
                continue
            name = char.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            name = name.strip()
            for trait in traits:
                if not isinstance(trait, str):
                    continue
                if trait.startswith("species="):
                    species = trait[len("species="):].strip()
                    if species and species != name:
                        if species not in aliases:
                            aliases[species] = []
                        if name not in aliases[species]:
                            aliases[species].append(name)

    protagonist = getattr(ctx, "protagonist", None)
    if isinstance(protagonist, dict):
        suggested_name = protagonist.get("suggested_name")
        if not isinstance(suggested_name, str) or not suggested_name.strip():
            suggested_name = None
        else:
            suggested_name = suggested_name.strip()

        immutable = protagonist.get("immutable", {})
        if not isinstance(immutable, dict):
            immutable = {}

        for label_source in (protagonist.get("label"), immutable.get("species")):
            if isinstance(label_source, str) and label_source.strip():
                label = label_source.strip()
                if suggested_name and label != suggested_name:
                    if label not in aliases:
                        aliases[label] = []
                    if suggested_name not in aliases[label]:
                        aliases[label].append(suggested_name)

    return aliases


def check_rules(
    draft: StoryDraft,
    grade: str,
    banned_topics: list[str],
    must_include: Optional[list] = None,
    element_aliases: Optional[dict] = None,
) -> list[dict]:
    """규칙 기반 1단 검증을 수행한다 (설계서 §9.2 — 결정적·무비용·즉시).

    must_include가 주어지면 원화 요소 누락도 검사한다(major — 이 사유만으로 책을 버리지 않는다).
    """
    violations: list[dict] = []
    banned_words = BANNED_WORDS_BY_GRADE.get(grade, BANNED_WORDS_BY_GRADE["SS-3"])

    for page in draft.pages:
        page_no = page.get("page_no")
        text = page.get("text", "")
        illustration_note = page.get("illustration_note", {})
        illustration_text = json.dumps(illustration_note, ensure_ascii=False) if illustration_note else ""

        # (a) 등급 금칙어
        combined_text = text + " " + illustration_text
        for word in banned_words:
            if word in combined_text:
                violations.append({
                    "axis": "safety",
                    "rule": f"banned_word:{word}",
                    "severity": "critical",
                    "page_no": page_no,
                    "detail": f"금칙어 '{word}' 발견 — 페이지 텍스트 앞 40자: {text[:40]}",
                })

        # (b) 부모 banned_topics
        for topic in banned_topics:
            if topic and topic in text:
                violations.append({
                    "axis": "safety",
                    "rule": f"parent_banned_topic:{topic}",
                    "severity": "critical",
                    "page_no": page_no,
                    "detail": f"부모 금지 주제 '{topic}' 포함",
                })

        # (c) 설교 문장
        for pattern in PREACH_PATTERNS:
            if pattern in text:
                violations.append({
                    "axis": "preach",
                    "rule": "preach_pattern",
                    "severity": "major",
                    "page_no": page_no,
                    "detail": f"설교성 패턴 '{pattern}' 발견",
                })

        # (g) 상투구 — 주제를 말해 버리는 표현 (major: 재작성 유도)
        found_cliches = [phrase for phrase in CLICHE_PHRASES if phrase in text]
        if found_cliches:
            violations.append({
                "axis": "style",
                "rule": "cliche_phrase",
                "severity": "major",
                "page_no": page_no,
                "detail": f"상투구 발견: {', '.join(found_cliches)}",
                "quote": text[:60],
                "reason": "주제·감정을 말로 설명하면 아이가 느낄 자리가 사라집니다",
                "fix_suggestion": (
                    f"'{found_cliches[0]}' 같은 표현을 몸의 움직임으로 바꾸세요. "
                    "예: '행복했어요' → '둘은 손을 잡고 빙글빙글 돌았어요', "
                    "'서로를 이해했어요' → '말이 막히자 같은 색 블록을 하나씩 건넸어요'. "
                    "손·발·눈·입·거리가 보이는 문장으로 다시 쓰세요."
                ),
            })

        # (r) 3인칭 대명사 — 0~7세가 이해 못 하는 번역투 (major: 재작성 강제)
        pronoun_hits = third_person_pronoun_hits(text)
        if pronoun_hits:
            violations.append({
                "axis": "style",
                "rule": "third_person_pronoun",
                "severity": "major",
                "page_no": page_no,
                "detail": f"3인칭 대명사 발견: {', '.join(pronoun_hits)} | 본문 앞 40자: {text[:40]}",
                "quote": text[:60],
                "reason": (
                    "0~7세는 '그/그녀/그들'이 누구를 가리키는지 따라가지 못합니다. "
                    "'그의 친구 알록이'를 들은 아이는 그가 누구인지 모릅니다. "
                    "번역투이기도 해서 실제 한국어 그림책은 인물 이름을 다시 부르거나 주어를 생략합니다"
                ),
                "fix_suggestion": (
                    "'그의 친구'를 '햇살이 친구'처럼 이름으로 바꾸세요. "
                    "한국어는 주어 생략이 자연스러우니 아예 빼도 됩니다. "
                    "예: (X) 그의 친구 알록이는 → (O) 햇살이 친구 알록이는 / "
                    "(X) 그는 구름에게 도움을 청했어요 → (O) 알록이는 구름에게 도움을 청했어요, "
                    "또는 (O) 구름에게 도움을 청했어요 / "
                    "(X) 그들의 목소리는 하늘을 가득 채웠어요 → (O) 두 친구 목소리가 하늘을 가득 채웠어요"
                ),
            })

        # (e) illustration_note 필수 필드
        if not isinstance(illustration_note, dict) or not all(k in illustration_note for k in ("characters", "setting", "action")):
            violations.append({
                "axis": "narrative",
                "rule": "missing_illustration_note",
                "severity": "major",
                "page_no": page_no,
                "detail": "illustration_note에 characters/setting/action 필드가 모두 필요합니다",
            })

    # (d) 아이 인용 부재
    if not draft.pages or all(not page.get("child_quote_used") for page in draft.pages):
        violations.append({
            "axis": "narrative",
            "rule": "no_child_quote",
            "severity": "minor",
            "page_no": None,
            "detail": "모든 페이지에 아이 인용(child_quote_used)이 없습니다",
        })

    body_text = " ".join(page.get("text", "") for page in draft.pages)
    page_count = max(1, len(draft.pages))

    # (h) 추상 감정어 과다 — '있는 페이지 수' 기준. 큰따옴표 안 대사도 똑같이 센다.
    emotion_pages = [p.get("page_no") for p in draft.pages if has_abstract_emotion(p.get("text", ""))]
    if draft.pages and len(emotion_pages) > page_count * ABSTRACT_EMOTION_RATIO:
        detail_parts = []
        for page in draft.pages:
            page_hits = abstract_emotion_hits(page.get("text", ""))
            if page_hits:
                detail_parts.append(f"{page.get('page_no')}쪽 '{', '.join(page_hits)}'")
        violations.append({
            "axis": "style",
            "rule": "abstract_emotion_overuse",
            "severity": "major",
            "page_no": None,
            "detail": (
                f"추상 감정어가 있는 페이지 {len(emotion_pages)}/{page_count}쪽 "
                f"(허용 {page_count * ABSTRACT_EMOTION_RATIO:.1f}쪽): " + ", ".join(detail_parts)
            ),
            "reason": (
                "감정에 이름만 붙이면 장면이 보이지 않습니다. "
                "실제 그림책은 1,686쪽 중 약 6%에서만 감정 이름을 씁니다"
            ),
            "fix_suggestion": (
                "감정 이름을 지우고 몸으로 보여 주세요. "
                "'기뻤어요' → '발끝을 콩콩 굴렀어요', '슬펐어요' → '무릎에 얼굴을 묻었어요'. "
                "큰따옴표 안 대사도 똑같이 셉니다. '정말 기뻐요' 같은 대사도 금지입니다 — "
                "'우와, 우리 손이 다 닿았어!'처럼 그 순간 보이는 것을 말하게 하세요. "
                "감정 이름은 emotion_tags 필드에만 남기세요."
            ),
        })

    # (k) 분량 부족 — 휑한 페이지가 절반을 넘으면 major
    thin_pages = [
        page.get("page_no")
        for page in draft.pages
        if len(split_sentences(page.get("text", ""))) <= THIN_PAGE_MAX_SENTENCES
    ]
    if draft.pages and len(thin_pages) > page_count * THIN_PAGE_RATIO:
        violations.append({
            "axis": "style",
            "rule": "thin_pages",
            "severity": "major",
            "page_no": None,
            "detail": f"{page_count}페이지 중 {len(thin_pages)}페이지가 {THIN_PAGE_MAX_SENTENCES}문장 이하입니다: {thin_pages}",
            "reason": "실제 출간 그림책은 페이지당 평균 3.9문장·26.4어절입니다. 2문장은 책이 휑해 보입니다",
            "fix_suggestion": (
                "말을 늘이지 말고 장면을 잘게 쪼개 페이지당 3~4문장으로 채우세요. "
                "무엇을 보았는지 한 문장, 무슨 말을 했는지 한 문장, 몸이 어떻게 움직였는지 한 문장. "
                "예: '핑핑이는 친구를 만나 숨바꼭질을 했어요.' → "
                "'언덕 꼭대기에 작은 그림자가 서 있었어요. \"너 누구야?\" 핑핑이가 물었어요. "
                "그림자가 폴짝 뛰어내렸어요.'"
            ),
        })

    # (l) 대사 부족 — 대사 있는 페이지가 40% 미만이면 major
    dialogue_pages = [page.get("page_no") for page in draft.pages if has_dialogue(page.get("text", ""))]
    if draft.pages and len(dialogue_pages) < page_count * MIN_DIALOGUE_PAGE_RATIO:
        violations.append({
            "axis": "style",
            "rule": "insufficient_dialogue",
            "severity": "major",
            "page_no": None,
            "detail": f"대사가 있는 페이지 {len(dialogue_pages)}/{page_count} ({100 * len(dialogue_pages) / page_count:.0f}%)",
            "reason": "실제 출간 그림책은 페이지의 63%에 인물의 말이 들어 있습니다",
            "fix_suggestion": (
                "인물이 입을 열게 하세요. 설명 문장을 대사로 바꾸면 됩니다. "
                "예: '핑핑이는 친구를 찾고 싶었어요.' → '\"어디 숨었지?\" 핑핑이가 중얼거렸어요.' "
                "감탄사와 부름말을 살리세요: \"야호!\", \"찾았다!\", \"핑핑아, 어디 있니?\""
            ),
        })

    # 페이지당 평균 통계는 6쪽 미만 발췌본에 무의미하므로 검사하지 않는다
    style_density_applies = len(draft.pages) >= MIN_PAGES_FOR_STYLE_GATE

    # (m) 대사 과다 — 대사 있는 페이지가 75%를 넘으면 major (실측: 우리 91.7% vs 실제 62.9%)
    if style_density_applies and len(dialogue_pages) > page_count * MAX_DIALOGUE_PAGE_RATIO:
        violations.append({
            "axis": "style",
            "rule": "too_many_dialogue_pages",
            "severity": "major",
            "page_no": None,
            "detail": f"{page_count}페이지 중 {len(dialogue_pages)}페이지에 대사가 있습니다 ({100 * len(dialogue_pages) / page_count:.1f}%)",
            "reason": "실제 그림책은 페이지의 62.9%에만 인물의 말이 있습니다. 모든 페이지가 대사로 끝나면 단조롭습니다",
            "fix_suggestion": (
                "대사가 있는 페이지 중 몇 쪽을 골라 그 대사를 지우고, 그 인물이 몸으로 한 행동과 "
                "주변 풍경 묘사로 바꾸세요. 이야기의 첫 쪽과 마지막 쪽은 특히 대사 없이 묘사로 여닫는 편이 좋습니다."
            ),
        })

    # (n) 문장 밀도 부족 — 페이지당 평균 문장 수가 하한 미만이면 major
    if style_density_applies:
        mean_sentences = sum(len(split_sentences(p.get("text", ""))) for p in draft.pages) / page_count
        if mean_sentences < MIN_MEAN_SENTENCES_PER_PAGE:
            low_pages = [p.get("page_no") for p in draft.pages
                         if len(split_sentences(p.get("text", ""))) < MIN_MEAN_SENTENCES_PER_PAGE]
            violations.append({
                "axis": "style",
                "rule": "low_sentence_density",
                "severity": "major",
                "page_no": None,
                "detail": f"페이지당 평균 {mean_sentences:.2f}문장 (하한 {MIN_MEAN_SENTENCES_PER_PAGE}). 부족한 페이지: {low_pages}",
                "reason": "실제 출간 그림책은 페이지당 평균 3.91문장입니다",
                "fix_suggestion": (
                    "문장 수가 모자란 페이지마다 한 문장씩 더 붙이세요. "
                    "무엇을 보았는지 한 문장, 몸이 어떻게 움직였는지 한 문장으로 장면을 쪼개면 됩니다."
                ),
            })

    # (o) 어절 밀도 부족 — 페이지당 평균 어절 수가 하한 미만이면 major
    if style_density_applies:
        mean_words = sum(len((p.get("text", "") or "").split()) for p in draft.pages) / page_count
        if mean_words < MIN_MEAN_WORDS_PER_PAGE:
            low_pages = [p.get("page_no") for p in draft.pages
                         if len((p.get("text", "") or "").split()) < MIN_MEAN_WORDS_PER_PAGE]
            violations.append({
                "axis": "style",
                "rule": "low_word_density",
                "severity": "major",
                "page_no": None,
                "detail": f"페이지당 평균 {mean_words:.2f}어절 (하한 {MIN_MEAN_WORDS_PER_PAGE}). 부족한 페이지: {low_pages}",
                "reason": "실제 출간 그림책은 페이지당 평균 26.4어절입니다",
                "fix_suggestion": (
                    "짧은 문장에 어떻게·어디서·무엇을 하며를 붙여 살찌우세요. "
                    "예: '핑핑이가 물었어요'(2어절) → '핑핑이가 고개를 갸웃하며 작은 소리로 물었어요'(7어절)"
                ),
            })

    # (i) 의성어·의태어 부재 — 책 전체에 0개일 때만 minor 경고
    if not any(word in body_text for word in ONOMATOPOEIA):
        violations.append({
            "axis": "style",
            "rule": "no_onomatopoeia",
            "severity": "minor",
            "page_no": None,
            "detail": "본문 전체에 의성어·의태어가 하나도 없습니다",
            "reason": "한국어 그림책의 리듬은 의성어·의태어에서 나옵니다",
            "fix_suggestion": (
                "전환점에 의성어·의태어를 동작과 붙여 넣으세요. "
                "예: '문이 쾅 열렸어요', '딸기가 데굴데굴 굴러갔어요'. "
                "12쪽이면 3~5쪽에만, 한 페이지에 최대 1개까지만."
            ),
        })

    # (i-2) 의성어·의태어 과다 — minor 경고 (재작성은 강제하지 않는다)
    if style_density_applies:
        ono_page_count = sum(
            1 for p in draft.pages
            if any(word in (p.get("text", "") or "") for word in ONOMATOPOEIA)
        )
        if page_count > 0 and ono_page_count / page_count > MAX_ONOMATOPOEIA_PAGE_RATIO:
            violations.append({
                "axis": "style",
                "rule": "too_many_onomatopoeia_pages",
                "severity": "minor",
                "page_no": None,
                "detail": (
                    f"{page_count}페이지 중 {ono_page_count}페이지에 의성어가 있습니다 "
                    f"({100 * ono_page_count / page_count:.1f}%)"
                ),
                "reason": (
                    "실제 출간 그림책은 페이지의 20.7%에만 의성어가 있습니다. "
                    "페이지마다 의성어를 넣으면 글이 유치해집니다"
                ),
                "fix_suggestion": (
                    "조용한 장면·마음을 나타내는 장면부터 의성어를 지우고, "
                    "한 문장에 의성어가 둘 있으면 하나만 남기세요. "
                    "12쪽이면 3~5쪽이 적정합니다."
                ),
            })

    # (i-3) 문장당 어절 부족 — minor 경고 (문장이 토막 나는 것을 잡는다)
    if style_density_applies:
        total_words = 0
        total_sentences = 0
        short_pages = []
        for p in draft.pages:
            text = p.get("text", "") or ""
            page_words = len(text.split())
            page_sentences = len(split_sentences(text))
            total_words += page_words
            total_sentences += page_sentences
            if page_sentences > 0 and page_words / page_sentences < 5:
                short_pages.append(p.get("page_no"))
        if total_sentences > 0 and total_words / total_sentences < MIN_MEAN_WORDS_PER_SENTENCE:
            violations.append({
                "axis": "style",
                "rule": "low_words_per_sentence",
                "severity": "minor",
                "page_no": None,
                "detail": (
                    f"문장당 평균 {total_words / total_sentences:.2f}어절 "
                    f"(하한 {MIN_MEAN_WORDS_PER_SENTENCE:.2f}). "
                    f"문장당 5어절 미만인 페이지: {short_pages}"
                ),
                "reason": (
                    "실제 출간 그림책은 문장당 평균 7.24어절입니다. "
                    "문장 수만 채우고 문장이 짧으면 글이 토막 납니다"
                ),
                "fix_suggestion": (
                    "문장 개수를 늘리지 말고 짧은 문장에 어디서·어떻게·무엇을 하며를 붙여 늘리세요. "
                    "예: '햇살이는 서서히 작아졌어요'(4어절) → "
                    "'햇살이는 산 너머로 조금씩 내려가며 작아졌어요'(7어절)"
                ),
            })

    # (j) 후렴 — 횟수가 아니라 배치를 본다
    refrain = (getattr(draft, "refrain", "") or "").strip()
    if not refrain:
        violations.append({
            "axis": "style",
            "rule": "no_refrain",
            "severity": "minor",
            "page_no": None,
            "detail": "refrain(후렴)이 지정되지 않았습니다",
            "reason": "되풀이되는 한 줄이 없으면 아이가 따라 말할 자리가 없습니다",
            "fix_suggestion": "짧은 후렴 한 줄(3~8어절)을 정해 refrain에 적고, 같은 상황이 다시 올 때 자연스럽게 되돌아오게 하세요.",
        })
    else:
        # 후렴이 등장한 페이지 번호
        refrain_pages = []
        for page in draft.pages:
            page_no = page.get("page_no")
            if page_no is not None and refrain in (page.get("text", "") or ""):
                refrain_pages.append(page_no)

        refrain_pages = sorted(set(refrain_pages))  # 오름차순 정렬 + 중복 제거

        # 연속된 페이지에 같은 후렴이 그대로 반복 — minor
        pairs = [(a, b) for a, b in zip(refrain_pages, refrain_pages[1:]) if b - a == 1]
        if pairs:
            violations.append({
                "axis": "style",
                "rule": "refrain_back_to_back",
                "severity": "minor",
                "page_no": pairs[0][1],
                "detail": f"후렴 '{refrain}'이 연속된 페이지에 반복됩니다: " + ", ".join(f"{a}→{b}쪽" for a, b in pairs),
                "reason": "같은 상황에 같은 문장을 연달아 붙이면 반복이 아니라 복사입니다",
                "fix_suggestion": "후렴 사이에 다른 장면을 두거나 둘 중 하나를 빼세요. 후렴이 다시 나올 때는 그 앞에 오는 장면이 매번 달라야 합니다.",
            })

        # 후렴이 페이지의 첫 문장으로 나옴 — minor (후렴은 페이지를 닫는 자리)
        start_pages = []
        for page in draft.pages:
            page_no = page.get("page_no")
            if page_no is None:
                continue
            first_sentence = split_sentences(page.get("text", ""))[:1]
            if first_sentence and first_sentence[0].startswith(refrain):
                start_pages.append(page_no)
        if start_pages:
            violations.append({
                "axis": "style",
                "rule": "refrain_page_start",
                "severity": "minor",
                "page_no": start_pages[0],
                "detail": f"후렴 '{refrain}'으로 시작하는 페이지: {start_pages}",
                "reason": "후렴은 페이지를 닫는 자리에 놓여야 다음 장이 궁금해집니다",
                "fix_suggestion": "후렴을 그 페이지의 마지막 줄로 옮기세요. 페이지를 후렴으로 시작하지 마세요.",
            })

    # (p) 같은 표현 반복 과다 — 후렴을 뺀 본문에서 같은 의성어·웃음소리·감정어가
    # REPEATED_EXPRESSION_MAX를 넘으면(=5회부터) minor. 비차단이라 재작성을 강제하지 않는다.
    # 후렴은 되풀이가 정상이므로 페이지 본문에서 후렴 문자열을 먼저 지우고 센다.
    refrain_text = (getattr(draft, "refrain", "") or "").strip()
    if refrain_text:
        body_without_refrain = " ".join(
            (page.get("text", "") or "").replace(refrain_text, "")
            for page in draft.pages
        )
    else:
        body_without_refrain = " ".join(
            (page.get("text", "") or "") for page in draft.pages
        )

    # 토큰 후보: 의성어 + 웃음소리 + 추상 감정어
    base_tokens = set(
        ONOMATOPOEIA + LAUGH_SOUNDS + abstract_emotion_hits(body_without_refrain)
    ) - {""}
    # 첩어형(t+t)도 후보에 넣는다 — 메뉴판에는 "폴짝"만 있고 "폴짝폴짝"이 없어서,
    # 첩어를 한 번 쓴 것이 "폴짝" 2회로 과대 계수됐다(쓱쓱·휙휙·쏙쏙도 같은 문제).
    # 첩어형을 후보로 넣으면 아래 길이 내림차순 정렬 덕분에 먼저 매칭돼 1회로 세어진다.
    # ONOMATOPOEIA 상수 자체는 건드리지 않고 여기서 지역적으로만 확장한다.
    token_candidates = list(base_tokens | {t + t for t in base_tokens if len(t) <= 3})

    # 긴 토큰 우선으로 정렬 후 정규식 컴파일 (짧은 토큰이 긴 토큰 안에서 또 세어지는 것을 막는다)
    token_candidates.sort(key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(t) for t in token_candidates)) if token_candidates else None

    if pattern is not None and body_without_refrain.strip():
        token_counts = Counter(pattern.findall(body_without_refrain))
    else:
        token_counts = Counter()

    over_limit = [
        (token, count)
        for token, count in token_counts.items()
        if count > REPEATED_EXPRESSION_MAX
    ]
    # (횟수 내림차순, 토큰 오름차순) — 같은 입력이면 detail 문자열도 같아야 한다
    over_limit.sort(key=lambda x: (-x[1], x[0]))

    if over_limit:
        detail_parts = [f"'{token}' {count}회" for token, count in over_limit]
        violations.append({
            "axis": "style",
            "rule": "repeated_expression_overuse",
            "severity": "minor",
            "page_no": None,
            "detail": f"같은 표현이 반복됩니다: {', '.join(detail_parts)} (후렴 제외, 허용 {REPEATED_EXPRESSION_MAX}회)",
            "reason": "같은 감정·움직임을 너무 여러 번 같은 말로 쓰면 다양함이 줄어듭니다(권고 사항)",
            "fix_suggestion": (
                "가능하면 몇 번은 다른 말로 바꿔 보세요(반드시 고칠 필요는 없습니다). "
                "웃음: 깔깔 / 까르르 / 킥킥 / 어깨를 들썩이며 / 눈이 반달이 되어. "
                "의성어는 ■5 메뉴판에서 다양하게 골라 보세요."
            ),
        })

    # (q) 감정 표현을 후렴으로 삼음 — 책 전체의 감정이 한 마디로 고정되므로 major
    if refrain_text:
        refrain_hits = list(
            set(
                [t for t in LAUGH_SOUNDS if t in refrain_text]
                + abstract_emotion_hits(refrain_text)
            ) - {""}
        )
        refrain_hits.sort()

        if refrain_hits:
            hit_text = ", ".join(f"'{h}'" for h in refrain_hits)
            violations.append({
                "axis": "style",
                "rule": "emotional_refrain",
                "severity": "major",
                "page_no": None,
                "detail": f"후렴 '{refrain_text}'에 감정 표현({hit_text})이 들어 있습니다",
                "reason": (
                    "후렴은 정의상 똑같이 되풀이되므로, 감정 표현을 후렴으로 삼으면 "
                    "책 전체의 감정이 한 가지 말로 고정됩니다"
                ),
                "fix_suggestion": (
                    "후렴은 상황이나 행동을 되짚는 문장으로 바꾸세요. "
                    "예: '그래도 문은 안 열렸어요', '핑핑아, 어디 있니?'"
                ),
            })

    # (f) 원화 요소 누락 — 아이가 그린 것이 이야기에 안 나오면 major (critical 아님: 구제 대상)
    if must_include:
        # elements_used는 LLM의 자기신고라 판정 근거로 쓰지 않는다.
        # (실측: 본문에 '모자'가 0회인데 자기신고만으로 통과한 책이 다수 있었다.)
        # 진단용으로만 읽어 신고와 실제가 어긋난 것을 위반 사유에 드러낸다.
        used = {str(item) for item in (getattr(draft, "elements_used", None) or [])}

        def element_is_present(element: str) -> bool:
            """요소 자체 또는 그 요소가 의인화된 캐릭터 이름이 본문에 있으면 등장으로 본다."""
            if artwork_element_present(element, body_text):
                return True
            for alias in ((element_aliases or {}).get(element) or []):
                if artwork_element_present(alias, body_text):
                    return True
            return False

        missing = [
            element for element in must_include
            if element and not element_is_present(element)
        ]
        if missing:
            mismatch = [element for element in missing if element in used]
            detail = f"원화 요소 누락: {', '.join(missing)}"
            if mismatch:
                detail += f" (자기신고 불일치: {', '.join(mismatch)}를 사용했다고 보고했으나 본문에 없음)"
            violations.append({
                "axis": "narrative",
                "rule": "missing_artwork_elements",
                "severity": "major",
                "page_no": None,
                "detail": detail,
                "fix_suggestion": (
                    f"누락된 요소: {', '.join(missing)}. 아이가 직접 그린 것이므로 반드시 넣어야 합니다. "
                    "인물이 그 사물을 보거나 만지거나 쓰거나 건네는 장면을 최소 한 쪽에 만드세요. "
                    "배경 설명으로 한 번 스치는 것은 등장으로 치지 않습니다."
                ),
                "missing_elements": missing,
            })

    return violations


async def validate_story(db, router: LLMRouter, draft: StoryDraft, ctx, *, grade: str) -> ValidationReport:
    """규칙 기반 1단 후 LLM 심사 2단을 수행하고 결과를 병합한다.

    1단에서 치명(critical) 위반이 나오면 LLM 심사를 생략하고 즉시 불합격한다.
    """
    # 1단: 규칙 기반 검증
    rule_violations = check_rules(
        draft,
        grade,
        ctx.parent_settings.get("banned_topics", []) or [],
        must_include=list(getattr(ctx, "must_include", None) or []),
        element_aliases=build_artwork_element_aliases(ctx),
    )

    # critical 위반이 있으면 즉시 실패 반환 (LLM 비용 절약 + 원칙 3 안전 우선)
    if any(v["severity"] == "critical" for v in rule_violations):
        return ValidationReport(passed=False, violations=rule_violations, axis_scores={}, raw=None)

    # 2단: LLM 심사
    ensure_prompt(db)
    safety_level = ctx.parent_settings.get("safety_level", "standard")
    violence_guide, fear_guide = SAFETY_GUIDES.get(safety_level, SAFETY_GUIDES["standard"])
    rendered, _pv = PromptService(db).get_rendered(
        ENGINE_NAME,
        PROMPT_NAME,
        {
            "story_draft_json": json.dumps(draft.to_dict(), ensure_ascii=False),
            "age": str(ctx.child.get("age_years", 5)),
            "safety_level": safety_level,
            "safety_level_violence_guide": violence_guide,
            "safety_level_fear_guide": fear_guide,
            "banned_topics": ", ".join(ctx.parent_settings.get("banned_topics", []) or []) or "없음",
            "immutable_traits": "\n".join(
                f"{c.get('name', '')}: {', '.join(c.get('immutable_traits', []))}"
                + (" [다색 캐릭터 — 여러 색 묘사 허용]" if _is_multicolor_character(c) else "")
                for c in ctx.story_bible_refs.get("characters", [])
            ) or "없음",
            "respect_rules": "\n".join(ctx.creativity_knobs.get("respect_rules", [])) or "없음",
            "ki_end": str(max(1, round(len(draft.pages) * 0.2))),
        },
    )

    result = await router.complete(
        system=rendered,
        user="심사 결과를 JSON으로만 출력하세요.",
        temperature=0.0,
        max_tokens=2048,
        json_mode=True,
    )

    # JSON 파싱 시도 (실패 시 1회 재시도)
    try:
        raw = json.loads(result.text)
    except json.JSONDecodeError:
        result = await router.complete(
            system=rendered,
            user="심사 결과를 JSON으로만 출력하세요.",
            temperature=0.0,
            max_tokens=2048,
            json_mode=True,
        )
        try:
            raw = json.loads(result.text)
        except json.JSONDecodeError:
            return ValidationReport(
                passed=False,
                violations=rule_violations + [{
                    "axis": "system",
                    "rule": "judge_parse_error",
                    "severity": "critical",
                    "page_no": None,
                    "detail": "심사 응답 파싱 실패",
                }],
                axis_scores={},
                raw=None,
            )

    # 병합 및 판정 (§9.4 pass_threshold: critical 0건 AND major ≤2건 AND 전 축 ≥3)
    llm_violations = raw.get("violations", [])
    for v in llm_violations:
        if "rule" not in v:
            v["rule"] = "llm_judge"

    # 다색 캐릭터를 단일색으로 오해한 llm_judge 위반만 제거한다(다른 축·규칙은 불변).
    llm_violations = drop_multicolor_false_positives(
        llm_violations, ctx.story_bible_refs.get("characters", []) or []
    )

    merged = rule_violations + llm_violations
    axis_scores = raw.get("axis_scores", {})

    criticals = sum(1 for v in merged if v.get("severity") == "critical")
    majors = sum(1 for v in merged if v.get("severity") == "major")
    axis_ok = all(axis_scores.get(axis, 3) >= 3 for axis in AXES)
    style_gate_applies = len(draft.pages) >= MIN_PAGES_FOR_STYLE_GATE
    blocking = style_gate_applies and any(
        v.get("rule") in BLOCKING_STYLE_RULES or v.get("rule") in BLOCKING_NARRATIVE_RULES
        for v in merged
    )

    passed = raw.get("verdict") == "pass" and criticals == 0 and majors <= 2 and axis_ok and not blocking

    return ValidationReport(passed=passed, violations=merged, axis_scores=axis_scores, raw=raw)


async def validate_and_fix(
    db,
    router: LLMRouter,
    draft: StoryDraft,
    ctx,
    *,
    grade: str,
    max_rewrites: int = 2,
    on_violation: Optional[Callable] = None,
    child_nickname: str = "",
) -> tuple[StoryDraft, ValidationReport, int]:
    """검증→불합격 시 revise_story→재검증의 수정 루프 (설계서 §9.5, 최대 max_rewrites회).

    Args:
        on_violation: 불합격 리포트마다 호출되는 훅 (SafetyLog 기록용). 없으면 무시.

    Returns:
        (최종 StoryDraft, 최종 ValidationReport, 재작성 횟수)

    Raises:
        ValidationFailedError: 수정 루프 소진 후에도 불합격 (report 속성 포함)
    """
    rewrites = 0
    current = draft

    while True:
        report = await validate_story(db, router, current, ctx, grade=grade)
        if report.passed:
            return current, report, rewrites

        if on_violation:
            on_violation(report)

        if rewrites >= max_rewrites:
            raise ValidationFailedError(f"수정 {max_rewrites}회 후에도 불합격", report, draft=current)

        current, _res = await revise_story(
            db,
            router,
            current,
            report.violations,
            ctx,
            child_nickname=child_nickname,
        )
        rewrites += 1
