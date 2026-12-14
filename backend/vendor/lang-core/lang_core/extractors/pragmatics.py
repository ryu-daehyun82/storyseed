from __future__ import annotations

from typing import List, Optional, Tuple

from .. import observe

OBS_EXTRACTOR = "llm:observe/0.1"
TURN_EXTRACTOR = "rule:turns/0.1"


def turn_metrics(sample) -> dict:
    """turns None → {"has_turns": False}. 아니면: n_child_turns, n_adult_turns, child_response_rate (adult 턴 바로 다음이 child 턴인 횟수 / n_adult_turns, adult 0 이면 None), mean_child_turn_eojeol (child 턴 텍스트를 공백 분리한 토큰 수 평균, child 0 이면 None), one_word_response_ratio (토큰 수 <= 1 인 child 턴 비율, child 0 이면 None), has_turns True."""
    turns = getattr(sample, "turns", None)
    if not turns:
        return {"has_turns": False}

    n_child = 0
    n_adult = 0
    child_token_counts = []
    response_count = 0

    for idx, turn in enumerate(turns):
        speaker = getattr(turn, "speaker", None)
        text = getattr(turn, "text", "") or ""
        if speaker == "child":
            n_child += 1
            child_token_counts.append(len(text.split()))
        elif speaker == "adult":
            n_adult += 1
            if idx + 1 < len(turns) and getattr(turns[idx + 1], "speaker", None) == "child":
                response_count += 1

    if n_adult > 0:
        child_response_rate = round(response_count / float(n_adult), 3)
    else:
        child_response_rate = None

    if n_child > 0:
        mean_child_turn_eojeol = round(sum(child_token_counts) / float(n_child), 3)
        one_word = sum(1 for c in child_token_counts if c <= 1)
        one_word_response_ratio = round(one_word / float(n_child), 3)
    else:
        mean_child_turn_eojeol = None
        one_word_response_ratio = None

    return {
        "has_turns": True,
        "n_child_turns": n_child,
        "n_adult_turns": n_adult,
        "child_response_rate": child_response_rate,
        "mean_child_turn_eojeol": mean_child_turn_eojeol,
        "one_word_response_ratio": one_word_response_ratio,
    }


def _first_one_word_child_turn(sample):
    turns = getattr(sample, "turns", None) or []
    for turn in turns:
        if getattr(turn, "speaker", None) == "child":
            text = getattr(turn, "text", "") or ""
            if len(text.split()) <= 1:
                return text
    return None


def extract(sample, utts, obs: Optional[dict]) -> Tuple[dict, List]:
    """metrics = turn_metrics(sample) + {"pragmatics_observations": {key: answer} or None, "pragmatics_score": 답한(None 아닌) 키들의 True 비율(소수 3자리) 또는 답한 키 없으면 None, "has_context": bool(turns or (context and context.get("stem")))}.
    events:
      - OFF_TOPIC_RESPONSE (gate REVIEW, conf 0.7, llm extractor): obs 있고 on_topic answer False. evidence: 그 관찰이 grounded 면 그 evidence/pos, 아니면 utts[0] 텍스트/위치 (utts 비면 생략).
      - ONE_WORD_RESPONSES (gate COMMIT, conf 0.9, rule extractor): has_turns and n_child_turns >= 3 and one_word_response_ratio >= 0.5. evidence = 첫 한 단어 child 턴 텍스트, pos = sample.text.find(그 텍스트) (>=0 이면 범위, 아니면 0,0). severity = one_word_response_ratio."""
    from ..contracts import FeatureEvent

    metrics = turn_metrics(sample)

    context = getattr(sample, "context", None)
    has_context = bool(getattr(sample, "turns", None)) or bool(context and context.get("stem"))
    metrics["has_context"] = has_context

    if obs is None:
        metrics["pragmatics_observations"] = None
        metrics["pragmatics_score"] = None
    else:
        answers = {}
        for key in observe.PRAGMATICS_KEYS:
            item = obs.get(key)
            answers[key] = item.get("answer") if isinstance(item, dict) else None
        metrics["pragmatics_observations"] = answers
        known = [a for a in answers.values() if a is not None]
        if known:
            metrics["pragmatics_score"] = round(sum(1 for a in known if a is True) / float(len(known)), 3)
        else:
            metrics["pragmatics_score"] = None

    events: List = []

    if obs is not None:
        on_topic = obs.get("on_topic")
        on_topic_answer = on_topic.get("answer") if isinstance(on_topic, dict) else None
        if on_topic_answer is False:
            evidence_text = None
            pos_start = 0
            pos_end = 0
            if isinstance(on_topic, dict) and on_topic.get("grounded") is True:
                evidence_text = on_topic.get("evidence") or ""
                pos_start = on_topic.get("pos_start", 0)
                pos_end = on_topic.get("pos_end", 0)
            if not evidence_text and utts:
                evidence_text = utts[0].text
                pos_start = utts[0].start
                pos_end = utts[0].end
            if evidence_text:
                events.append(FeatureEvent(
                    type="OFF_TOPIC_RESPONSE",
                    severity=0.7,
                    evidence_text=evidence_text,
                    pos_start=pos_start,
                    pos_end=pos_end,
                    confidence=0.7,
                    extractor=OBS_EXTRACTOR,
                    gate="REVIEW",
                ))

    if metrics.get("has_turns") and (metrics.get("n_child_turns") or 0) >= 3:
        ratio = metrics.get("one_word_response_ratio")
        if ratio is not None and ratio >= 0.5:
            text = _first_one_word_child_turn(sample)
            if text:
                pos = (getattr(sample, "text", "") or "").find(text)
                if pos >= 0:
                    pos_start = pos
                    pos_end = pos + len(text)
                else:
                    pos_start = 0
                    pos_end = 0
                events.append(FeatureEvent(
                    type="ONE_WORD_RESPONSES",
                    severity=ratio,
                    evidence_text=text,
                    pos_start=pos_start,
                    pos_end=pos_end,
                    confidence=0.9,
                    extractor=TURN_EXTRACTOR,
                    gate="COMMIT",
                ))

    return metrics, events
