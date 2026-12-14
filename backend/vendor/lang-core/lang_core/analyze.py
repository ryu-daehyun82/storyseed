from __future__ import annotations

from typing import Dict, List

from .contracts import AnalysisOutput, FeatureEvent, LanguageSample, validate_event_against_text
from .tokenize import utterances
from typing import Optional

from .extractors import sentence, vocab, connective, fluency
from .extractors import elaboration, pragmatics, comprehension
from .audio import load_envelope
from .observe import observe, ELABORATION_KEYS, PRAGMATICS_KEYS, CAUSAL_KEYS, Observer
from .norms import age_band, dimensions_from_metrics

ENGINE_VERSION = "lang_core/0.1.0"


def _check_turns(sample: LanguageSample) -> None:
    """sample.turns 가 None 이면 통과. 아니면 child 턴 text 들을 "\\n" 으로 이은 문자열이 sample.text 와 같아야 한다. 다르면 ValueError("text must equal child turns joined by newline")."""
    if sample.turns is None:
        return
    joined = "\n".join(t.text for t in sample.turns if t.speaker == "child")
    if joined != sample.text:
        raise ValueError("text must equal child turns joined by newline")


def analyze(sample: LanguageSample, observer: Optional[Observer] = None) -> AnalysisOutput:
    _check_turns(sample)

    utts = utterances(sample.text, sample.turns)

    metrics: Dict[str, object] = {}
    feature_events: List[FeatureEvent] = []

    s_metrics, s_events = sentence.extract(sample, utts)
    metrics.update(s_metrics)
    feature_events.extend(s_events)

    v_metrics, v_events = vocab.extract(sample, utts)
    metrics.update(v_metrics)
    feature_events.extend(v_events)

    c_metrics, c_events = connective.extract(sample, utts)
    metrics.update(c_metrics)
    feature_events.extend(c_events)

    env = None
    if sample.audio_path:
        env = load_envelope(sample.audio_path)      # 파일 오류는 호출자(숙주)에게 전파
    f_metrics, f_events = fluency.extract(sample, env, sample.word_timestamps,
                                          audio_quality_ok=sample.audio_quality_ok)
    metrics.update(f_metrics)
    feature_events.extend(f_events)

    # LLM 관찰 축 — 관찰자가 주입된 경우에만. 관찰은 예/아니오+원문 인용, 점수는 코드.
    has_context = bool(sample.turns) or bool(sample.context and sample.context.get("stem"))
    obs = None
    if observer is None:
        metrics["observer_status"] = "none"
    else:
        keys = list(ELABORATION_KEYS) + list(CAUSAL_KEYS)
        if has_context:
            keys += list(PRAGMATICS_KEYS)
        observations, meta = observe(sample, observer, keys)
        metrics["observer_status"] = meta["status"]
        metrics["observer_meta"] = meta
        if meta["status"] == "ok":
            obs = observations
    e_metrics, e_events = elaboration.extract(sample, utts, obs, int(metrics.get("total_eojeol") or 0))
    metrics.update(e_metrics)
    feature_events.extend(e_events)
    p_metrics, p_events = pragmatics.extract(sample, utts, obs)
    metrics.update(p_metrics)
    feature_events.extend(p_events)

    k_metrics, k_events = comprehension.extract(sample, utts)
    metrics.update(k_metrics)
    feature_events.extend(k_events)

    for ev in feature_events:
        validate_event_against_text(ev, sample.text)

    dims, gates = dimensions_from_metrics(metrics)

    total_eojeol = metrics.get("total_eojeol")
    mlu_w_value = metrics.get("mlu_w")
    if total_eojeol is None or total_eojeol < 5:
        mlu_w_value = None
    age_comparison = {
        "mlu_w": age_band("mlu_w", mlu_w_value, sample.subject_profile, register=sample.register)
    }

    notes: List[str] = ["provisional_normalization"]
    profile = sample.subject_profile
    if profile is not None and profile.dominant is not None and profile.dominant != "ko":
        notes.append("non_dominant_language")
    if not utts:
        notes.append("empty_sample")

    return AnalysisOutput(
        engine_version=ENGINE_VERSION,
        metrics=metrics,
        dimensions=dims,
        gates=gates,
        feature_events=feature_events,
        age_comparison=age_comparison,
        notes=notes,
    )
