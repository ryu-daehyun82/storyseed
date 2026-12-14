from __future__ import annotations

import json
import os
from typing import Optional, Tuple, Dict

from .contracts import DIMENSIONS, SubjectProfile

PROVISIONAL = True                     # 정규화 상수는 L1 검증 전 잠정값
MLU_W_FULL_SCALE = 6.0                 # sentence_structure = clamp(mlu_w / 6.0, 0, 1)
MIN_EOJEOL = {"sentence_structure": 5, "vocabulary": 10, "coherence": 8}
REFERENCE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "reference", "language_norms.json"
)
_reference_cache: Optional[dict] = None


def load_reference(path: Optional[str] = None) -> dict:
    """path(기본 REFERENCE_FILE) 의 JSON 을 읽는다. 파일 없음/파싱 실패/"bands" 키 없음 → {"bands": {}}. 결과를 모듈 캐시에 둔다(path 가 None 일 때만 캐시 사용)."""
    global _reference_cache
    use_cache = path is None
    if use_cache and _reference_cache is not None:
        return _reference_cache
    target = path if path is not None else REFERENCE_FILE
    data: dict = {"bands": {}}
    try:
        with open(target, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
    except (OSError, ValueError):
        loaded = None
    if isinstance(loaded, dict) and "bands" in loaded:
        data = loaded
    if use_cache:
        _reference_cache = data
    return data


def clamp01(x: float) -> float:
    if x < 0.0:
        return 0.0
    if x > 1.0:
        return 1.0
    return float(x)


def age_band(
    metric: str,
    value: Optional[float],
    profile: Optional[SubjectProfile],
    reference: Optional[dict] = None,
    register: str = "spontaneous",
) -> dict:
    """반환 dict 는 항상 키 band, reason, value, age_months 를 가진다."""
    age_months = profile.age_months if profile is not None else None
    out = {"band": "unknown", "reason": None, "value": value, "age_months": age_months,
           "register": register}

    # 1. value is None
    if value is None:
        out["reason"] = "insufficient_input"
        return out

    # 2. profile 없음 또는 age_months 없음
    if profile is None or profile.age_months is None:
        out["reason"] = "age_unknown"
        return out

    # 3. dominant 언어가 ko 가 아님
    if profile.dominant is not None and profile.dominant != "ko":
        out["reason"] = "non_dominant_language"
        return out

    # 4. 참조 구간 탐색
    ref = reference if reference is not None else load_reference()
    bands = ref.get("bands", {}).get(metric, [])
    picked = None
    saw_other_register = False
    for band in bands:
        if band.get("register", "spontaneous") != register:
            # 측정 양식이 다른 밴드는 쓰지 않는다 — 읽기 발화 기준을 자발화에 대면 안 된다
            saw_other_register = True
            continue
        lo = band.get("age_min_months")
        hi = band.get("age_max_months")
        if lo is None or hi is None:
            continue
        if lo <= age_months <= hi:
            picked = band
            break
    if picked is None:
        out["reason"] = "register_mismatch" if saw_other_register else "no_reference_band"
        return out

    # 5. 기준값 비교
    if value >= picked["low"]:
        out["band"] = "age_typical"
    else:
        out["band"] = "monitor"
    out["reason"] = None
    out["source"] = picked.get("source")
    out["low"] = picked["low"]
    return out


def dimensions_from_metrics(m: dict) -> Tuple[Dict[str, Optional[float]], Dict[str, dict]]:
    """m 은 세 추출기 metrics 의 병합 dict. 반환 (dimensions, gates), 둘 다 DIMENSIONS 의 8키 전부 포함."""
    dimensions: Dict[str, Optional[float]] = {}
    gates: Dict[str, dict] = {}

    total_eojeol = m.get("total_eojeol")
    total_words = m.get("total_words")

    # sentence_structure
    if total_eojeol is None or total_eojeol < MIN_EOJEOL["sentence_structure"]:
        dimensions["sentence_structure"] = None
        gates["sentence_structure"] = {"gate": "DEFER", "reason": "insufficient_input"}
    else:
        mlu_w = m.get("mlu_w") or 0.0
        dimensions["sentence_structure"] = round(clamp01(mlu_w / MLU_W_FULL_SCALE), 3)
        gates["sentence_structure"] = {"gate": "COMMIT", "reason": None}

    # vocabulary
    if total_words is None or total_words < 10:
        dimensions["vocabulary"] = None
        gates["vocabulary"] = {"gate": "DEFER", "reason": "insufficient_input"}
    else:
        mattr = m.get("mattr") or 0.0
        dimensions["vocabulary"] = round(mattr, 3)
        gates["vocabulary"] = {"gate": "COMMIT", "reason": None}

    # coherence
    if total_eojeol is None or total_eojeol < MIN_EOJEOL["coherence"]:
        dimensions["coherence"] = None
        gates["coherence"] = {"gate": "DEFER", "reason": "insufficient_input"}
    elif m.get("connective_count") == 0:
        dimensions["coherence"] = None
        gates["coherence"] = {"gate": "DEFER", "reason": "no_connectives"}
    else:
        share = m.get("dominant_connective_share") or 0.0
        dimensions["coherence"] = round(1.0 - share, 3)
        gates["coherence"] = {"gate": "COMMIT", "reason": None}

    # fluency — 오디오 기반 후보. 후보가 있으면 REVIEW(사람이 들어야 확정).
    if not m.get("audio_present"):
        dimensions["fluency"] = None
        gates["fluency"] = {"gate": "DEFER", "reason": "no_audio"}
    else:
        n_seg = max(1, int(m.get("n_voiced_segments") or 0))
        penalties = (int(m.get("long_pause_count") or 0) + int(m.get("repetition_candidates") or 0)
                     + int(m.get("prolongation_candidates") or 0) + int(m.get("block_candidates") or 0))
        short = (m.get("speech_sec") or 0.0) < 1.0
        dimensions["fluency"] = None if short else round(clamp01(1.0 - penalties / n_seg), 3)
        if not m.get("audio_quality_ok", True):
            gates["fluency"] = {"gate": "REVIEW", "reason": "audio_quality"}
        elif penalties > 0:
            gates["fluency"] = {"gate": "REVIEW", "reason": "candidates_present"}
        elif short:
            gates["fluency"] = {"gate": "DEFER", "reason": "insufficient_audio"}
        else:
            gates["fluency"] = {"gate": "COMMIT", "reason": None}

    # LLM 관찰 축 — 치료사 일치도(ceiling) 측정 전까지 값이 있어도 항상 REVIEW.
    status = m.get("observer_status", "none")
    _obs_reason = {"none": "no_observer", "error": "observer_error", "ungrounded": "ungrounded"}
    # elaboration
    lvl = m.get("elaboration_level")
    if status != "ok":
        dimensions["elaboration"] = None
        gates["elaboration"] = {"gate": "DEFER", "reason": _obs_reason.get(status, "no_observer")}
    elif lvl is None:
        dimensions["elaboration"] = None
        gates["elaboration"] = {"gate": "DEFER", "reason": "unclear_observation"}
    elif (total_eojeol or 0) < MIN_EOJEOL["sentence_structure"]:
        dimensions["elaboration"] = None
        gates["elaboration"] = {"gate": "DEFER", "reason": "insufficient_input"}
    else:
        dimensions["elaboration"] = round(lvl / 4.0, 3)
        gates["elaboration"] = {"gate": "REVIEW", "reason": "llm_observation"}
    # causal_expression = 인과 연결어 유무(0.5) + 관찰된 타당성(0.5)
    if status != "ok":
        dimensions["causal_expression"] = None
        gates["causal_expression"] = {"gate": "DEFER", "reason": _obs_reason.get(status, "no_observer")}
    else:
        score = (0.5 if (m.get("causal_token_count") or 0) > 0 else 0.0)
        score += 0.5 if m.get("causal_valid") is True else 0.0
        dimensions["causal_expression"] = round(score, 3)
        gates["causal_expression"] = {"gate": "REVIEW", "reason": "llm_observation"}
    # pragmatics
    if not m.get("has_context"):
        dimensions["pragmatics"] = None
        gates["pragmatics"] = {"gate": "DEFER", "reason": "no_context"}
    elif status != "ok":
        dimensions["pragmatics"] = None
        gates["pragmatics"] = {"gate": "DEFER", "reason": _obs_reason.get(status, "no_observer")}
    elif m.get("pragmatics_score") is None:
        dimensions["pragmatics"] = None
        gates["pragmatics"] = {"gate": "DEFER", "reason": "unclear_observation"}
    else:
        dimensions["pragmatics"] = round(float(m["pragmatics_score"]), 3)
        gates["pragmatics"] = {"gate": "REVIEW", "reason": "llm_observation"}

    # comprehension — 다시 말하기 회상률(결정론) 과 지시 수행률의 평균(있는 것만).
    parts = [v for v in (m.get("recall_rate"), m.get("instruction_rate")) if isinstance(v, (int, float))]
    if not parts:
        dimensions["comprehension"] = None
        gates["comprehension"] = {"gate": "DEFER", "reason": "no_expected_elements"}
    else:
        dimensions["comprehension"] = round(sum(parts) / len(parts), 3)
        gates["comprehension"] = {"gate": "COMMIT", "reason": None}

    # 나머지 축은 추출기 미제공
    for dim in DIMENSIONS:
        if dim in dimensions:
            continue
        dimensions[dim] = None
        gates[dim] = {"gate": "DEFER", "reason": "extractor_unavailable"}

    for dim in DIMENSIONS:
        dimensions.setdefault(dim, None)
        gates.setdefault(dim, {"gate": "DEFER", "reason": "extractor_unavailable"})

    return dimensions, gates
