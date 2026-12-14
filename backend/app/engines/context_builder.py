"""Story Context Engine (Context Builder) — 설계서 §3 구현.

이질적 입력 5종(그림 분석, 음성 의도, 아동 프로필, 부모 설정, Bible/시리즈 이력)을
하나의 표준 StoryContext(v2.0)로 정규화하고, 충돌 해소 규칙 CR-1~CR-6을 적용한다.

핵심 원칙(§3.3): 내용 축에서는 아이가 왕, 안전·형식 축에서는 부모가 왕.
두 축은 서로 침범하지 않는다.
"""

import json
import uuid
from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Optional

from app.engines.image_understanding import ArtworkAnalysis
from app.engines.protagonist import is_multicolor
from app.engines.speech_understanding import SpeechIntent
from app.services.bible_service import inherit_for_new_book
from app.models import Book

BUILDER_VERSION = "ctx-builder/2.0"
MUST_INCLUDE_MAX = 8          # 프롬프트에 강제 주입할 원화 요소 상한 (그림 최대 6장).
                              # 그림 3장이면 객체가 6~9개까지 나온다. 6에서 자르면 한 그림의 요소가
                              # 통째로 사라진다(실측: 다중 그림 프로젝트 44건 중 8건이 6개 초과,
                              # 1건은 한 그림의 요소가 전부 잘렸다).
                              # 12쪽 책에 요소 8개면 쪽당 0.7개라 요소 나열이 되지 않는다.
SCHEMA_ID = "storyseed/contracts/story_context/v2.0"

# 이미지 간 상충 신호 감지용 키워드 그룹 (같은 그룹에서 서로 다른 축이 동시에 나타나면 conflict)
CONFLICT_KEYWORD_GROUPS = {
    "time_of_day": {"day": ["낮", "아침", "대낮", "햇빛", "해가"], "night": ["밤", "저녁", "달", "별", "어두운"]},
    "season": {"summer": ["여름", "더운", "바다", "수영"], "winter": ["겨울", "눈", "추운", "눈사람"]},
    "weather": {"clear": ["맑", "화창", "햇살"], "rain": ["비", "빗", "폭우", "우산"]},
}

# 설계서 §3.3 입력 소스별 신뢰도 가중치
SOURCE_WEIGHTS = {
    "speech_intent": 1.00,    # STT confidence < 0.55면 0.70 감쇠. 단 character_naming은 무관 1.00
    "story_bible": 0.90,      # immutable_traits는 1.00
    "artwork_analysis": 0.75, # object confidence 비례 감쇠 (0.75 * p)
    "series_history": 0.50,   # 참고 신호, 충돌 시 항상 양보
}

SPEECH_CONF_FLOOR = 0.55
SPEECH_DECAYED_WEIGHT = 0.70
DEV_STAGE_DEFAULT_SETTINGS = {"A": "집과 놀이터", "B": "친숙한 숲", "C": "학교와 동네"}
DEFAULT_STYLE_FINGERPRINT = {"medium": "watercolor", "palette": "warm_pastel", "note": "따뜻한 수채 기본 스타일"}


def age_from_birth(birth_year_month: date, today: Optional[date] = None) -> int:
    """아이의 만 나이를 계산합니다.

    Args:
        birth_year_month: 아이의 생년월일
        today: 기준 날짜 (기본값: 오늘)

    Returns:
        만 나이 (음수는 0으로 처리)
    """
    if today is None:
        today = date.today()

    age = today.year - birth_year_month.year
    if (today.month, today.day) < (birth_year_month.month, birth_year_month.day):
        age -= 1

    return max(0, age)


def dev_stage(age: int) -> str:
    """나이에 따른 발달 단계를 결정합니다.

    Args:
        age: 아이의 만 나이

    Returns:
        발달 단계 ("A": 3~5세, "B": 6~7세, "C": 8~9세)
    """
    if age < 3:
        return "A"
    elif age <= 5:
        return "A"
    elif age <= 7:
        return "B"
    else:
        return "C"


def vocab_level_for_age(age: int) -> int:
    """나이에 따른 어휘 수준을 결정합니다.

    Args:
        age: 아이의 만 나이

    Returns:
        어휘 수준 (1~5)
    """
    if age <= 4:
        return 1
    elif age == 5:
        return 2
    elif age <= 7:
        return 3
    elif age == 8:
        return 4
    else:
        return 5


@dataclass
class StoryContext:
    """스토리 컨텍스트 데이터 클래스 (스키마 v2.0)."""

    context_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    child: dict = field(default_factory=dict)
    artwork_analysis: dict = field(default_factory=dict)
    speech_intent: Optional[dict] = None
    parent_settings: dict = field(default_factory=dict)
    story_bible_refs: dict = field(default_factory=dict)
    series_context: dict = field(default_factory=dict)
    creativity_knobs: dict = field(default_factory=dict)
    assembly_meta: dict = field(default_factory=dict)
    requires_parent_review: bool = False
    common_elements: dict = field(default_factory=dict)   # 여러 장 그림의 공통 요소 병합 결과
    must_include: list = field(default_factory=list)      # 이야기에 최소 1회 등장시켜야 할 원화 요소
    protagonist: Optional[dict] = None                    # 자동 선정된 주인공 (ProtagonistPick.to_dict())

    def to_dict(self) -> dict:
        """StoryContext를 딕셔너리로 변환합니다.

        Returns:
            모든 필드를 포함한 딕셔너리
        """
        return asdict(self)


def resolve_conflicts(
    speech: Optional[SpeechIntent],
    art: Optional[ArtworkAnalysis],
    parent: dict,
    *,
    bible: Optional[dict] = None
) -> tuple[dict, list[dict]]:
    """설계서 §3.4 충돌 해소 규칙(CR-1~CR-6)을 적용합니다.

    내용 충돌(아이 말 vs 그림 분석)은 아이 말 우선 + 창의적 정당화,
    안전 충돌(banned_topics·safety_flags)은 부모 설정 우선(제외+로그).

    Args:
        speech: 음성 이해 결과 (없으면 None)
        art: 그림 분석 결과
        parent: 부모 설정 dict ({"safety_level", "banned_topics", ...})
        bible: inherit_for_new_book 반환 dict (없으면 None)

    Returns:
        (resolved 딕셔너리, 충돌 해소 로그 리스트)
    """
    resolved = {
        "key_elements": [],
        "excluded_elements": [],
        "creative_justification_hints": [],
        "setting_hint": None,
        "requires_parent_review": False,
    }
    logs: list[dict] = []

    key_elements: list[str] = []
    if speech:
        key_elements = list(speech.key_elements) if speech.key_elements else []
    elif art is not None:
        key_elements = [obj.get("label", "") for obj in (art.objects or []) if obj.get("label")][:4]
        if art.mood:
            key_elements.append(art.mood)
        logs.append({"rule": "CR-6", "field": "speech_intent", "sources": ["artwork_analysis"], "decision": "inferred_from_artwork", "note": "음성 무입력 — 그림에서 추론"})

    # CR-3: 아이 말 vs 부모 안전 설정 — "형식은 부모, 마음은 아이"
    banned_topics = parent.get("banned_topics", []) or []
    excluded = []
    for elem in key_elements[:]:
        for topic in banned_topics:
            if topic.lower() in elem.lower():
                excluded.append(elem)
                key_elements.remove(elem)
                logs.append({
                    "rule": "CR-3",
                    "field": "key_elements",
                    "sources": ["speech_intent", "parent_settings"],
                    "decision": "excluded_by_parent_safety",
                    "note": f"부모 금지 소재 '{topic}' — 요소 제외, 강도 변환 대상"
                })
                break

    resolved["excluded_elements"] = excluded

    # CR-1: 아이 말 vs 그림 분석 — "아이 말 우선 + 창의적 정당화"
    if speech and key_elements and art is not None:
        art_labels = [obj.get("label", "") for obj in art.objects] if art.objects else []
        art_colors = art.colors or []
        art_scene = art.scene_guess or ""
        art_mood = art.mood or ""
        art_candidates = art_labels + art_colors + [art_scene, art_mood]

        for elem in key_elements[:]:
            has_match = False
            for candidate in art_candidates:
                if candidate and (elem.lower() in candidate.lower() or candidate.lower() in elem.lower()):
                    has_match = True
                    break

            if not has_match:
                hint = f'"{elem}"은(는) 그림에서 확인되지 않지만 아이 설정이다. 이야기 속에서 자연스럽게 이유를 만들어라(마법·도움·상상 등). 아이 설정을 부정하는 전개(\'사실은 아니었어\') 금지.'
                resolved["creative_justification_hints"].append(hint)
                logs.append({
                    "rule": "CR-1",
                    "field": "key_elements",
                    "sources": ["speech_intent", "artwork_analysis"],
                    "decision": "child_speech_kept",
                    "note": f'"{elem}"은(는) 그림에서 근거 없음, 창의적 정당화 필요'
                })

    resolved["key_elements"] = key_elements

    # CR-2: 아이 말 vs Bible 기존 설정 — "성장 서사로 조화"
    if bible and speech and key_elements:
        bible_chars = bible.get("characters", []) or []
        for char in bible_chars:
            char_name = char.get("name", "")
            if char_name and any(
                char_name.lower() in elem.lower() or elem.lower() in char_name.lower()
                for elem in key_elements
            ):
                logs.append({
                    "rule": "CR-2",
                    "field": "story_bible_refs",
                    "sources": ["speech_intent", "story_bible"],
                    "decision": "harmonize_growth",
                    "note": "성격(불변)은 유지하고 행동(가변)으로 수용"
                })

    # CR-4: 그림 vs Bible 시각 특징 — "매칭 임계 이원화"
    if bible and art is not None and art.objects:
        bible_chars = bible.get("characters", []) or []
        for obj in art.objects:
            obj_label = obj.get("label", "")
            for char in bible_chars:
                char_kind = char.get("kind") or ""
                char_name = char.get("name", "")
                if char_kind and obj_label and (
                    char_kind.lower() in obj_label.lower()
                    or obj_label.lower() in char_kind.lower()
                ):
                    if any(char_name.lower() in elem.lower() for elem in key_elements):
                        logs.append({
                            "rule": "CR-4",
                            "field": "artwork_analysis",
                            "sources": ["artwork_analysis", "story_bible"],
                            "decision": "bible_match_confirmed",
                            "note": "삽화는 Bible 시각 특징 기준"
                        })

    # CR-3(안전 플래그): 부적절 요소 감지 시 부모 검토 요구
    if art is not None and art.safety_flags:
        resolved["requires_parent_review"] = True
        logs.append({
            "rule": "CR-3",
            "field": "artwork_analysis",
            "sources": ["artwork_analysis", "parent_settings"],
            "decision": "parent_review_required",
            "note": f"안전 플래그: {', '.join(str(f) for f in art.safety_flags)}"
        })

    # CR-5: 다중 발화 충돌 — "최후 발화 우선"
    if speech and speech.cleaned_text:
        text_lower = speech.cleaned_text.lower()
        if "아니다" in text_lower or "아니야" in text_lower:
            logs.append({
                "rule": "CR-5",
                "field": "speech_intent",
                "sources": ["speech_intent"],
                "decision": "last_utterance_wins",
                "note": "최후 발화 우선 원칙 적용"
            })

    # CR-6: 무입력 슬롯 — "그림에서 최소 추론, 발명은 낮은 단계로"
    if not speech and (art is None or not art.scene_guess):
        resolved["setting_hint"] = "familiar_default"
        logs.append({
            "rule": "CR-6",
            "field": "artwork_analysis",
            "sources": [],
            "decision": "conservative_fill",
            "note": "무입력 슬롯은 친숙 공간으로 보수적으로 채움, 과도한 발명 금지"
        })

    if art is None:
        logs.append({
            "rule": "CR-6",
            "field": "artwork_analysis",
            "sources": ["speech_intent"],
            "decision": "inferred_from_speech",
            "note": "그림 무입력 — 발화에서 추론"
        })

    return resolved, logs


def decide_expansion_level(
    age: int,
    stage: str,
    speech: Optional[SpeechIntent],
    parent: dict,
    volume_number: int,
    override: Optional[int] = None
) -> int:
    """확장 레벨을 결정합니다 (설계서 §7.2).

    Args:
        age: 아이의 만 나이
        stage: 발달 단계
        speech: 음성 이해 결과
        parent: 부모 설정
        volume_number: 시리즈 권 번호
        override: 부모 오버라이드 값

    Returns:
        확장 레벨 (1~5)
    """
    if override is not None:
        return max(1, min(5, override))

    if age <= 4:
        base = 1
    elif age <= 6:
        base = 2
    elif age <= 8:
        base = 3
    else:
        base = 4

    if speech and speech.key_elements and len(speech.key_elements) >= 2:
        base += 1
    elif not speech:
        base -= 1

    if volume_number <= 1:
        base = min(base, 3)

    if parent.get("safety_level") == "strict":
        base = min(base, 3)

    return max(1, min(5, base))


def merge_artwork_analyses(analyses: list) -> dict:
    """여러 장의 그림 분석 결과를 코드 규칙으로 병합한다 (LLM 호출 없음 — 비용·지연 절약).

    Args:
        analyses: ArtworkAnalysis 리스트 (그림 업로드 순서)

    Returns:
        공통 요소 dict — repeated_objects / all_objects / repeated_colors /
        mood_summary / style_fingerprint / conflicts / source_count
    """
    if not analyses:
        return {
            "repeated_objects": [],
            "all_objects": [],
            "repeated_colors": [],
            "mood_summary": {"dominant": "", "diverse": False, "moods": []},
            "style_fingerprint": {},
            "conflicts": [],
            "source_count": 0,
        }

    # 1) 객체 합집합 — label 기준, confidence는 최대값 유지, appears_in은 등장 그림 수
    object_map = {}
    object_order = []

    for idx, analysis in enumerate(analyses):
        seen_labels = set()
        for obj in (getattr(analysis, "objects", None) or []):
            if not isinstance(obj, dict):
                continue
            label = obj.get("label", "")
            if not isinstance(label, str) or not label.strip():
                continue
            label = label.strip()

            confidence = obj.get("confidence", 0.0)
            if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
                confidence = 0.0

            if label not in object_map:
                object_map[label] = {"dict": dict(obj), "max_confidence": float(confidence), "appears_in": set()}
                object_order.append(label)
            elif confidence > object_map[label]["max_confidence"]:
                object_map[label]["dict"] = dict(obj)
                object_map[label]["max_confidence"] = float(confidence)

            seen_labels.add(label)

        # 한 그림 안에서 같은 label이 여러 번 나와도 1회로 계수
        for label in seen_labels:
            object_map[label]["appears_in"].add(idx)

    all_objects = []
    for label in object_order:
        entry = object_map[label]
        merged = dict(entry["dict"])
        merged["label"] = label
        merged["confidence"] = entry["max_confidence"]
        merged["appears_in"] = len(entry["appears_in"])
        merged["source_indices"] = sorted(entry["appears_in"])  # 출처 그림 인덱스 (0-based, 오름차순)
        all_objects.append(merged)

    # 파이썬 sort는 이미 안정 정렬이므로 첫 등장 순서가 동점 타이브레이커가 된다
    all_objects.sort(key=lambda x: (-x.get("appears_in", 0), -x.get("confidence", 0.0)))

    repeated_objects = [
        {"label": obj["label"], "count": obj["appears_in"]}
        for obj in all_objects
        if obj.get("appears_in", 0) >= 2
    ]

    # 2) 반복 색상 — 그림당 1회만 계수, 첫 등장 표기 유지
    color_map = {}
    color_order = []
    for analysis in analyses:
        seen_colors = set()
        for color in (getattr(analysis, "colors", None) or []):
            if not isinstance(color, str) or not color.strip():
                continue
            stripped = color.strip()
            key = stripped.lower()
            if key not in color_map:
                color_map[key] = {"original": stripped, "count": 0, "order": len(color_order)}
                color_order.append(key)
            seen_colors.add(key)
        for key in seen_colors:
            color_map[key]["count"] += 1

    repeated_colors = [color_map[k]["original"] for k in color_order if color_map[k]["count"] >= 2]
    repeated_colors.sort(key=lambda c: (-color_map[c.lower()]["count"], color_map[c.lower()]["order"]))

    # 3) 분위기 요약 — 최빈값 + 다양성 플래그
    moods = []
    for analysis in analyses:
        mood = getattr(analysis, "mood", "")
        if isinstance(mood, str) and mood.strip():
            moods.append(mood.strip())

    distinct_moods = list(dict.fromkeys(moods))  # 첫 등장 순서 유지
    mood_counter = Counter(moods)
    dominant = ""
    if mood_counter:
        top_count = max(mood_counter.values())
        for mood in distinct_moods:  # 동점이면 먼저 나온 분위기 우선
            if mood_counter[mood] == top_count:
                dominant = mood
                break

    mood_summary = {
        "dominant": dominant,
        "diverse": len(distinct_moods) >= 2,
        "moods": distinct_moods,
    }

    # 4) 스타일 지문은 첫 장 기준 — 원화 스타일 계승 일관성
    first_style = getattr(analyses[0], "style_fingerprint", None)
    style_fingerprint = dict(first_style) if isinstance(first_style, dict) else {}

    # 5) 상충 신호 감지 — 감지만 하고 해소하지 않는다 (해소는 CR-7이 담당)
    conflicts = []
    for group_name, axes_dict in CONFLICT_KEYWORD_GROUPS.items():
        axis_hits = {}
        for idx, analysis in enumerate(analyses):
            mood = getattr(analysis, "mood", "") or ""
            scene_guess = getattr(analysis, "scene_guess", "") or ""
            if not isinstance(mood, str):
                mood = ""
            if not isinstance(scene_guess, str):
                scene_guess = ""
            text = (mood + " " + scene_guess).lower()
            for axis_name, keywords in axes_dict.items():
                for keyword in keywords:
                    if keyword.lower() in text:
                        axis_hits.setdefault(axis_name, set()).add(idx)
                        break
        if len(axis_hits) >= 2:
            sorted_axes = sorted(axis_hits)
            conflicts.append({
                "kind": group_name,
                "axes": sorted_axes,
                "detail": f"{group_name}: {sorted_axes[0]} vs {sorted_axes[1]} — 이미지 간 상충 신호",
            })

    return {
        "repeated_objects": repeated_objects,
        "all_objects": all_objects,
        "repeated_colors": repeated_colors,
        "mood_summary": mood_summary,
        "style_fingerprint": style_fingerprint,
        "conflicts": conflicts,
        "source_count": len(analyses),
    }


def select_must_include(all_objects: list, max_count: int = MUST_INCLUDE_MAX, source_count: int = 0) -> list:
    """아이가 그린 그림 여러 장에서 각 그림마다 최소 1개씩 반드시 포함되도록 필수 등장 요소를 고른다.

    전체를 confidence로 줄세워 상위 N개만 자르면 한 그림의 요소가 통째로 빠질 수 있다.
    그래서 1단계로 그림별 쿼터 1개씩을 먼저 확보하고, 남은 자리만 정렬 순서대로 채운다.

    Args:
        all_objects: (-appears_in, -confidence)로 정렬된 dict 리스트.
                     각 원소는 label(str), source_indices(list[int], 0-based 그림 인덱스)를 가진다.
        max_count: 최대 선택 개수.
        source_count: 그림 총 개수. 0 이하면 all_objects의 source_indices에서 추정한다.

    Returns:
        label 문자열 리스트(중복 없음). 쿼터분을 앞에, 나머지 채우기분을 뒤에 배치한 뒤 절단한다.
    """
    if not all_objects or max_count <= 0:
        return []

    if source_count <= 0:
        max_index = -1
        for obj in all_objects:
            if isinstance(obj, dict) and isinstance(obj.get("source_indices"), list):
                for idx in obj["source_indices"]:
                    if isinstance(idx, int) and not isinstance(idx, bool) and idx >= 0:
                        max_index = max(max_index, idx)
        source_count = max_index + 1 if max_index >= 0 else 1

    valid_objects = []
    for obj in all_objects:
        if not isinstance(obj, dict):
            continue
        label = obj.get("label", "")
        if not isinstance(label, str) or not label.strip():
            continue
        label = label.strip()
        source_indices = obj.get("source_indices", [])
        if not isinstance(source_indices, list):
            source_indices = []
        filtered_indices = [
            idx for idx in source_indices
            if isinstance(idx, int) and not isinstance(idx, bool) and idx >= 0
        ]
        valid_objects.append({"label": label, "source_indices": filtered_indices})

    if not valid_objects:
        return []

    selected_labels = set()
    quota_labels = []
    quota_first_index = {}

    # 1단계 — 그림별 쿼터: 그림 인덱스 오름차순으로 각 그림에서 1개씩 확보
    for source_idx in range(source_count):
        for obj_idx, obj in enumerate(valid_objects):
            if source_idx in obj["source_indices"] and obj["label"] not in selected_labels:
                quota_labels.append(obj["label"])
                selected_labels.add(obj["label"])
                quota_first_index[obj["label"]] = obj_idx
                break

    # 2단계 — 나머지 채우기: 정렬 순서대로
    remaining_labels = []
    for obj in valid_objects:
        if obj["label"] not in selected_labels:
            selected_labels.add(obj["label"])
            remaining_labels.append(obj["label"])

    # 쿼터분은 등장 순서로 정렬해 맨 앞에 둔다 — 절단되어도 그림별 대표가 살아남는다
    quota_labels_sorted = sorted(quota_labels, key=lambda l: quota_first_index.get(l, float("inf")))

    result = []
    seen = set()
    for label in quota_labels_sorted:
        if label not in seen:
            result.append(label)
            seen.add(label)
    for label in remaining_labels:
        if label not in seen:
            result.append(label)
            seen.add(label)
    return result[:max_count]


def build_story_context(
    db,
    *,
    project,
    child,
    profile,
    artwork_analysis: Optional[ArtworkAnalysis] = None,
    speech_intent: Optional[SpeechIntent] = None,
    artwork_analyses: Optional[list] = None,
    protagonist: Optional[dict] = None,
) -> StoryContext:
    """설계서 §3.5 조립 알고리즘에 따라 StoryContext를 구성합니다.

    Args:
        db: SQLAlchemy 세션
        project: Project 모델 인스턴스
        child: Child 모델 인스턴스
        profile: ChildProfile 모델 인스턴스
        artwork_analysis: 그림 분석 결과
        speech_intent: 음성 이해 결과 (없으면 None)

    Returns:
        조립된 StoryContext 객체
    """
    # 다중 그림 하위호환: 리스트가 오면 우선하고, 없으면 단일 인자를 1장짜리 리스트로 취급
    analyses = list(artwork_analyses) if artwork_analyses else ([artwork_analysis] if artwork_analysis is not None else [])
    artwork_analysis = analyses[0] if analyses else None

    if artwork_analysis is None and speech_intent is None:
        raise ValueError("그림과 음성 입력이 모두 없습니다")

    common_elements = merge_artwork_analyses(analyses)
    must_include = select_must_include(
        common_elements["all_objects"],
        max_count=MUST_INCLUDE_MAX,
        source_count=common_elements.get("source_count", 0),
    )

    # Phase 0. 나이·발달 단계 파생
    age = age_from_birth(child.birth_year_month)
    stage = dev_stage(age)

    # Phase 1. Bible 로드 (시리즈면 스냅샷 상속, 아니면 라이브)
    bible_ctx = inherit_for_new_book(db, project)

    # 부모 설정 구성 (education_tags 최대 2개 — 3개 이상은 설교)
    parent = {
        "safety_level": profile.safety_level or "standard",
        "banned_topics": list(profile.banned_topics or []),
        "education_tags": list(profile.education_goals or [])[:2],
        "artwork_preserve_mode": (project.options or {}).get("artwork_preserve_mode", "original_as_is"),
        "language_style": (project.options or {}).get("language_style"),
    }

    # Phase 2~3. 충돌 해소 (내용 축=아이 우선, 안전 축=부모 우선)
    resolved, logs = resolve_conflicts(speech_intent, artwork_analysis, parent, bible=bible_ctx)

    # 시리즈 컨텍스트 (현재 코드베이스에 없는 입력은 optional 처리)
    is_series = project.series_id is not None
    if is_series:
        volume_number = db.query(Book).filter(Book.series_id == project.series_id).count() + 1
    else:
        volume_number = 1

    series_context = {
        "is_series": is_series,
        "series_id": project.series_id,
        "volume_number": volume_number,
        "previous_volume_summary": None,
        "unresolved_hooks": [],
        "recurring_motifs": [],
    }

    # 확장 레벨 결정 (§7.2)
    options = project.options or {}
    expansion = decide_expansion_level(
        age, stage, speech_intent, parent, volume_number,
        override=options.get("expansion_level")
    )

    # respect_rules 컴파일 (§7.3 — 아이 설정은 이야기의 공리)
    respect_rules = []
    if speech_intent:
        for elem in resolved["key_elements"]:
            respect_rules.append(f"'{elem}'은(는) 아이 설정이다. 부정·번복 금지.")

    for hint in resolved["creative_justification_hints"]:
        respect_rules.append(hint)

    if bible_ctx:
        for char in bible_ctx.get("characters", []) or []:
            immutable = char.get("immutable", {}) or {}
            char_name = char.get("name", "")
            multi = is_multicolor(immutable)
            for key, value in immutable.items():
                if key == "multicolor":
                    continue
                elif key == "color" and multi:
                    respect_rules.append(
                        f"{char_name}의 color={value} (immutable, 다색). 여러 색을 함께 지닌 "
                        f"캐릭터이므로 장면마다 다른 색을 언급해도 설정 위반이 아니다. "
                        f"단일 색으로 고정하지 말 것."
                    )
                elif key == "palette" and multi:
                    respect_rules.append(
                        f"{char_name}의 대표 색들: {value} (참고용, 이 목록으로 색을 "
                        f"제한하지 말 것)."
                    )
                else:
                    respect_rules.append(
                        f"{char_name}의 {key}={value} (immutable). 변경 금지."
                    )

    # Phase 4. Bible 요약 주입본 생성 (토큰 예산 내)
    bible_characters = []
    for i, char in enumerate((bible_ctx or {}).get("characters", []) or []):
        immutable = char.get("immutable", {}) or {}
        mutable = char.get("mutable", {}) or {}
        name = char.get("name", "")
        kind = char.get("kind") or ""
        parts = [f"{name}: {kind}."] + [f"{k}: {v}" for k, v in immutable.items()] + [f"{k}: {v}" for k, v in mutable.items()]
        summary = " ".join(parts)[:400]
        bible_characters.append({
            "character_id": f"chr_{i}",
            "name": name,
            "summary_for_llm": summary,
            "immutable_traits": [f"{k}={v}" for k, v in immutable.items()],
            "current_arc": None,
            "is_new_this_volume": False,
        })
    story_bible_refs = {"characters": bible_characters, "world": None}

    creativity_knobs = {
        "expansion_level": expansion,
        "respect_rules": respect_rules,
        "humor_level": max(0, min(3, options.get("humor_level", 1))),
        "target_page_count": project.target_page_count or 12,
        "target_sentences_per_page": {"A": 1, "B": 2, "C": 3}[stage],
    }

    child_dict = {
        "child_ref": f"chd_{child.id[:8]}",
        "age_years": age,
        "dev_stage": stage,
        "vocab_level": vocab_level_for_age(age),
        "attention_span_pages": creativity_knobs["target_page_count"],
        "interests_tags": options.get("interests_tags", []),
        "locale": profile.language or "ko",
    }

    if artwork_analysis is not None:
        artwork_dict = {
            "objects": artwork_analysis.objects,
            "palette": artwork_analysis.colors,
            "mood": artwork_analysis.mood,
            "scene_hint": artwork_analysis.scene_guess or (DEV_STAGE_DEFAULT_SETTINGS[stage] if resolved["setting_hint"] else None),
            "style_fingerprint": artwork_analysis.style_fingerprint,
            "safety_flags": artwork_analysis.safety_flags,
        }
        if common_elements["source_count"] >= 2:
            # 여러 장이면 합집합 객체와 첫 장 스타일(계승 일관성)로 대체
            artwork_dict["objects"] = common_elements["all_objects"]
            artwork_dict["style_fingerprint"] = common_elements["style_fingerprint"]
            artwork_dict["palette"] = common_elements["repeated_colors"] or artwork_analysis.colors
            # CR-7: 이미지 간 모순은 오류가 아니라 서사로 흡수한다
            for conflict in common_elements["conflicts"]:
                logs.append({
                    "rule": "CR-7",
                    "field": "artwork_analyses",
                    "sources": ["artwork_analysis"],
                    "decision": "absorbed_as_narrative",
                    "note": f"{conflict['detail']} — 시간 경과·관점 차이·꿈·날씨 변화로 흡수. 주인공 정체성과 핵심 소품 색상은 고정.",
                })
    else:
        artwork_dict = {
            "objects": [{"label": e, "confidence": 0.5, "inferred_from": "speech"} for e in resolved["key_elements"][:5]],
            "palette": [],
            "mood": (speech_intent.emotion if speech_intent else "") or "",
            "scene_hint": DEV_STAGE_DEFAULT_SETTINGS[stage],
            "style_fingerprint": dict(DEFAULT_STYLE_FINGERPRINT),
            "safety_flags": [],
        }

    if speech_intent:
        speech_dict = {
            "transcript_cleaned": speech_intent.cleaned_text,
            "confidence": speech_intent.confidence,
            "intent": speech_intent.intent,
            "key_elements": resolved["key_elements"],
            "emotion": speech_intent.emotion,
        }
    else:
        speech_dict = None

    # Phase 5. 조립·기록 (재현성 원장)
    temp_assembly = {
        "child": child_dict,
        "artwork_analysis": artwork_dict,
        "speech_intent": speech_dict,
        "story_bible_refs": story_bible_refs,
        "creativity_knobs": creativity_knobs,
        "parent_settings": parent,
        "series_context": series_context,
    }
    token_estimate = len(json.dumps(temp_assembly, ensure_ascii=False, default=str)) // 3

    assembly_meta = {
        "builder_version": BUILDER_VERSION,
        "conflict_resolutions": logs,
        "dropped_inputs": resolved["excluded_elements"],
        "token_estimate": token_estimate,
    }

    requires_parent_review = resolved["requires_parent_review"]

    return StoryContext(
        child=child_dict,
        artwork_analysis=artwork_dict,
        speech_intent=speech_dict,
        story_bible_refs=story_bible_refs,
        creativity_knobs=creativity_knobs,
        parent_settings=parent,
        series_context=series_context,
        assembly_meta=assembly_meta,
        requires_parent_review=requires_parent_review,
        common_elements=common_elements,
        must_include=must_include,
        protagonist=protagonist if isinstance(protagonist, dict) and protagonist else None,
    )


def summarize_for_prompt(ctx: StoryContext, max_chars: int = 2000) -> str:
    """StoryContext를 Story Engine 주입용 한국어 텍스트로 압축 요약합니다.

    Bible 캐릭터는 이름+핵심 특징만 포함하며, 토큰 예산 원칙(§15)에 따라
    max_chars를 넘으면 절단합니다.

    Args:
        ctx: StoryContext 객체
        max_chars: 최대 문자 수 (초과 시 절단)

    Returns:
        압축된 한국어 요약 문자열
    """
    lines = []

    # 주인공은 프롬프트 최상단에 고정한다 — 이야기·삽화의 정체성 기준점
    protagonist = getattr(ctx, "protagonist", None)
    if isinstance(protagonist, dict) and protagonist:
        p_name = str(protagonist.get("suggested_name") or protagonist.get("label") or "").strip()
        p_kind = str(protagonist.get("category") or "").strip()
        immutable = protagonist.get("immutable")
        if not isinstance(immutable, dict):
            immutable = {}
        p_visual = str(immutable.get("visual") or immutable.get("visual_details") or "").strip()
        if p_name:
            detail = ", ".join([part for part in (p_kind, p_visual) if part])
            lines.append(f"주인공: {p_name} ({detail})" if detail else f"주인공: {p_name}")

    age = ctx.child.get("age_years", 0)
    stage = ctx.child.get("dev_stage", "")
    vocab_level = ctx.child.get("vocab_level", "")
    lines.append(f"[아이] {age}세 (발달단계 {stage}, 어휘수준 {vocab_level})")

    common = ctx.common_elements or {}
    if common.get("source_count", 0) >= 2:
        # 여러 장: 개별 분석 원문 대신 공통 요소 중심으로 압축 (토큰 예산 §15)
        lines.append(f"[그림 {common['source_count']}장]")
        repeated = ", ".join(f"{item['label']}({item['count']}장)" for item in common.get("repeated_objects", [])[:6])
        if repeated:
            lines.append(f"- 반복 등장: {repeated}")
        colors = ", ".join(common.get("repeated_colors", [])[:5])
        if colors:
            lines.append(f"- 반복 색: {colors}")
        mood_summary = common.get("mood_summary", {})
        if mood_summary.get("dominant"):
            diverse_note = " (장마다 다름)" if mood_summary.get("diverse") else ""
            lines.append(f"- 분위기: {mood_summary['dominant']}{diverse_note}")
        for conflict in common.get("conflicts", []):
            lines.append(f"- 상충({conflict['kind']}): 시간 경과·관점 차이·꿈·날씨 변화로 자연스럽게 설명할 것")
    elif ctx.artwork_analysis and ctx.artwork_analysis.get("objects"):
        labels = ", ".join([obj.get("label", "") for obj in ctx.artwork_analysis["objects"][:5]])
        mood = ctx.artwork_analysis.get("mood", "")
        scene_hint = ctx.artwork_analysis.get("scene_hint") or "미상"
        lines.append(f"[그림] 객체: {labels} / 분위기: {mood} / 배경: {scene_hint}")

    # 원화 요소 필수 등장 지시 — 그림이 1장이든 여러 장이든 항상 나간다.
    # 한 줄 나열로는 LLM이 자주 무시해서(실측: 최근 15권 중 11권이 '모자' 0회),
    # 출처 그림 표기 + 구체 장면 요구 + 자기점검까지 블록으로 지시한다.
    if ctx.must_include:
        source_map = {}
        for obj in (ctx.common_elements or {}).get("all_objects", []) or []:
            if not isinstance(obj, dict):
                continue
            label = obj.get("label", "")
            src = obj.get("source_indices")
            if label and isinstance(src, list) and src:
                source_map[label] = src

        lines.append("[아이가 그린 것 — 반드시 본문에 등장]")
        lines.append(
            "아래는 아이가 직접 그린 그림에서 뽑은 것입니다. "
            "하나라도 빠지면 아이는 자기 그림이 쓰이지 않았다고 느낍니다."
        )
        for idx, label in enumerate(ctx.must_include, start=1):
            src = source_map.get(label)
            if src:
                src_text = "·".join(f"그림{i + 1}" for i in sorted(src))
                lines.append(f"{idx}) {label} ({src_text})")
            else:
                lines.append(f"{idx}) {label}")
        lines.append(
            "- 각 요소는 본문에 최소 한 번, 인물이 보거나 만지거나 쓰거나 건네는 구체적인 장면으로 "
            "등장해야 합니다. 배경 설명으로 한 번 스치는 것은 등장으로 치지 않습니다."
        )
        lines.append(
            "- 이름을 살짝 바꿔 부르는 것은 괜찮지만(예: '태양'을 '해님'으로), "
            "요소 자체를 다른 것으로 바꾸지는 마세요."
        )
        lines.append(
            "- 다 쓴 뒤 요소마다 몇 쪽에 나왔는지 세어 보세요. "
            "0쪽인 요소가 있으면 그 요소가 나오는 장면을 넣어 다시 쓰세요."
        )

    if ctx.speech_intent:
        transcript = ctx.speech_intent.get("transcript_cleaned", "")
        key_elements = ctx.speech_intent.get("key_elements", [])
        key_str = ", ".join(key_elements) if key_elements else ""
        lines.append(f"[아이 말] {transcript} / 핵심: {key_str}")

    if ctx.story_bible_refs and ctx.story_bible_refs.get("characters"):
        char_summaries = []
        names = []
        for char in ctx.story_bible_refs["characters"]:
            name = char.get("name", "")
            if name:
                summary = char.get("summary_for_llm", "")[:80]
                char_summaries.append(f"{name}({summary})")
                names.append(name)
        if char_summaries:
            lines.append("[등장인물 설정집 — 이 아이의 공식 출연진] " + ", ".join(char_summaries))
            lines.append(
                "[출연 가능 인물] " + ", ".join(names)
                + " — 이 목록 밖의 인물을 새로 만들지 마세요. 예외: 아이가 실제로 한 말에 나온 이름."
            )

    if ctx.creativity_knobs and ctx.creativity_knobs.get("respect_rules"):
        lines.append("[불가침]")
        for rule in ctx.creativity_knobs["respect_rules"]:
            lines.append(f"- {rule}")

    if ctx.assembly_meta and ctx.assembly_meta.get("conflict_resolutions"):
        cr_notes = []
        for log in ctx.assembly_meta["conflict_resolutions"]:
            if log.get("rule") == "CR-1" and log.get("note"):
                cr_notes.append(log["note"])
        if cr_notes:
            lines.append("[창의 정당화] " + ", ".join(cr_notes))

    if ctx.parent_settings and ctx.parent_settings.get("banned_topics"):
        banned = ", ".join(ctx.parent_settings["banned_topics"])
        lines.append(f"[금지 소재] {banned}")

    if ctx.parent_settings and ctx.parent_settings.get("education_tags"):
        edu_tags = ", ".join(ctx.parent_settings["education_tags"])
        lines.append(f"[교육목표] {edu_tags} (설교 금지, 행동으로 보여주기)")

    target_pages = ctx.creativity_knobs.get("target_page_count", 12)
    expansion_level = ctx.creativity_knobs.get("expansion_level", 3)
    lines.append(
        f"[형식] {target_pages}페이지, 확장레벨 {expansion_level} "
        "(페이지당 문장 수·어절 수는 아래 [분량 계획]만 따르세요)"
    )

    summary_text = "\n".join(lines)
    if len(summary_text) > max_chars:
        summary_text = summary_text[:max_chars]

    return summary_text
