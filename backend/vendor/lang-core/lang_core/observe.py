from __future__ import annotations

import json
from typing import Callable, Optional, Sequence, Tuple

Observer = Callable[[str, str], str]

KEY_DESCRIPTIONS = {   # 한국어 한 줄 설명. 관찰자 프롬프트에 그대로 들어간다
    "has_full_sentence": "주어와 서술어가 갖춰진 완전한 문장이 하나 이상 있는가",
    "states_cause": "어떤 일의 원인이나 이유를 말하는가",
    "describes_process": "일이 일어나는 과정이나 순서를 설명하는가",
    "relates_concepts": "두 가지 이상의 개념이나 대상을 서로 연결지어 말하는가",
    "on_topic": "주어진 상황이나 질문과 관련된 내용을 말하는가",
    "answers_question": "질문에 실제로 답하는가",
    "situation_understood": "상황이 어떤 상황인지 이해한 표현이 있는가",
    "emotion_recognized": "등장인물이나 상대의 감정을 알아차린 표현이 있는가",
    "expression_appropriate": "그 상황에 맞는 말이나 행동을 제안·표현하는가",
    "cause_is_valid": "말한 원인이나 이유가 상황과 맞고 말이 되는가",
}
ELABORATION_KEYS = ("has_full_sentence", "states_cause", "describes_process", "relates_concepts")
PRAGMATICS_KEYS = ("on_topic", "answers_question", "situation_understood", "emotion_recognized", "expression_appropriate")
CAUSAL_KEYS = ("cause_is_valid",)

SYSTEM_PROMPT = (
    "너는 아동 발화 관찰자다. 아래 발화를 읽고 각 항목에 대해 true(예) 또는 false(아니오)로 답한다. "
    "null(판단불가)은 발화가 비어 있거나 알아들을 수 없을 때만 쓴다. 그 외에는 반드시 true 또는 false 로 답한다. "
    "모든 항목에 빠짐없이 답한다. 점수를 매기지 말고, 평가·진단·판정 표현을 쓰지 말며, 발화에 없는 내용을 지어내지 않는다. "
    "answer 가 true 인 항목의 evidence 에는 발화 원문에서 글자 그대로 복사한 구절을 넣는다. false 면 빈 문자열. "
    "출력은 반드시 아래 JSON 하나만: "
    '{"observations": {"<항목키>": {"answer": true, "evidence": "<원문 인용>"}, "<항목키>": {"answer": false, "evidence": ""}}}'
)


def build_prompt(sample, keys: Sequence[str]) -> Tuple[str, str]:
    """user 프롬프트: (context.stem 이 있으면) "상황/질문: ..." 줄, (turns 가 있으면) "대화:" 와 각 턴 "- 어른: ..."/"- 아동: ...", 항상 "아동 발화:\n<sample.text>", 그리고 "항목:" 아래 "- <key>: <KEY_DESCRIPTIONS[key]>" 줄들. 마지막 줄 "JSON 만 출력." 반환 (SYSTEM_PROMPT, user)."""
    lines = []
    context = getattr(sample, "context", None)
    if context and context.get("stem"):
        lines.append("상황/질문: {}".format(context.get("stem")))
    turns = getattr(sample, "turns", None)
    if turns:
        lines.append("대화:")
        for turn in turns:
            speaker = getattr(turn, "speaker", None)
            label = "아동" if speaker == "child" else "어른"
            lines.append("- {}: {}".format(label, getattr(turn, "text", "")))
    lines.append("아동 발화:")
    lines.append(getattr(sample, "text", "") or "")
    lines.append("항목:")
    for key in keys:
        lines.append("- {}: {}".format(key, KEY_DESCRIPTIONS.get(key, "")))
    lines.append("항목 {}개 모두에 true/false 로 답하라. JSON 만 출력.".format(len(keys)))
    return SYSTEM_PROMPT, "\n".join(lines)


def _coerce_answer(v) -> Optional[bool]:
    """True/False → 그대로. None → None. 문자열: 소문자 strip 후 {"true","yes","예","y"}→True, {"false","no","아니오","아니요","n"}→False, 그 외 None. 숫자: 1→True, 0→False, 그 외 None."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "예", "y"):
            return True
        if s in ("false", "no", "아니오", "아니요", "n"):
            return False
        return None
    if isinstance(v, (int, float)):
        if v == 1:
            return True
        if v == 0:
            return False
        return None
    return None


def parse_observations(raw: str, keys: Sequence[str]) -> dict:
    """raw 에서 첫 '{' 부터 마지막 '}' 까지 잘라 json.loads. 실패하면 ValueError("observer output is not JSON"). obs = data.get("observations") 가 dict 아니면 ValueError. 각 key 에 대해 {"answer": _coerce_answer(item.get("answer")), "evidence": str(item.get("evidence") or "").strip()} (item 이 dict 아니면 answer None, evidence ""). 키 누락은 answer None."""
    text = raw or ""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0 or end < start:
        raise ValueError("observer output is not JSON")
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        raise ValueError("observer output is not JSON")
    if not isinstance(data, dict):
        raise ValueError("observer output is not JSON")
    obs = data.get("observations")
    if not isinstance(obs, dict):
        raise ValueError("observer output is not JSON")
    result = {}
    for key in keys:
        item = obs.get(key)
        if isinstance(item, dict):
            answer = _coerce_answer(item.get("answer"))
            evidence = str(item.get("evidence") or "").strip()
        else:
            answer = None
            evidence = ""
        result[key] = {"answer": answer, "evidence": evidence}
    return result


def ground(observations: dict, text: str) -> dict:
    """각 항목에 grounded(bool), pos_start, pos_end 추가. evidence 가 비어있지 않고 text 에 부분문자열로 있으면 grounded True 와 find 위치, 아니면 False 와 (0,0). answer 가 None 인 항목은 grounded 판정에서 제외(grounded=None)."""
    source = text or ""
    for key, item in observations.items():
        if not isinstance(item, dict):
            continue
        if item.get("answer") is None:
            item["grounded"] = None
            item["pos_start"] = 0
            item["pos_end"] = 0
            continue
        evidence = item.get("evidence") or ""
        if item.get("answer") is False and not evidence:
            # '아니오' 는 인용할 근거가 없는 게 자연스럽다 — 근거 판정에서 제외
            item["grounded"] = None
            item["pos_start"] = 0
            item["pos_end"] = 0
            continue
        if evidence:
            pos = source.find(evidence)
        else:
            pos = -1
        if pos >= 0:
            item["grounded"] = True
            item["pos_start"] = pos
            item["pos_end"] = pos + len(evidence)
        else:
            item["grounded"] = False
            item["pos_start"] = 0
            item["pos_end"] = 0
    return observations


def grounded_ratio(observations: dict) -> float:
    """answer 가 None 이 아닌 항목 중 grounded True 비율. 그런 항목이 없으면 1.0."""
    total = 0
    good = 0
    for item in observations.values():
        if not isinstance(item, dict):
            continue
        if item.get("grounded") is None:
            continue
        total += 1
        if item.get("grounded") is True:
            good += 1
    if total == 0:
        return 1.0
    return good / float(total)


def observe(sample, observer: Observer, keys: Sequence[str]) -> Tuple[Optional[dict], dict]:
    """(observations, meta). meta = {"status": "ok"|"error"|"ungrounded", "error": Optional[str], "grounded_ratio": float, "n_keys": int}.
    observer 호출/파싱에서 어떤 예외가 나도 잡아서 status "error", error=str(ex)[:200], observations None.
    grounded_ratio < 0.5 이면 status "ungrounded" (observations 는 반환하되 숙주/코어가 쓰지 않는다)."""
    n_keys = len(keys)
    meta = {"status": "error", "error": None, "grounded_ratio": 0.0, "n_keys": n_keys}
    try:
        system, user = build_prompt(sample, keys)
        raw = observer(system, user)
        observations = parse_observations(raw, keys)
        observations = ground(observations, getattr(sample, "text", "") or "")
    except Exception as ex:
        meta["error"] = str(ex)[:200]
        return None, meta
    ratio = grounded_ratio(observations)
    meta["grounded_ratio"] = ratio
    if ratio < 0.5:
        meta["status"] = "ungrounded"
        return observations, meta
    meta["status"] = "ok"
    return observations, meta
