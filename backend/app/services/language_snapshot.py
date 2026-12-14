"""언어 샘플 스냅샷 — 음성 메모 전사(원문)를 lang_core 로 분석해 child_language_snapshots 에 남긴다(설계서 §4.5).

원칙: 보호자 비노출. 교과/난이도 점수와 합산 금지. 자발화 연령 밴드가 아직 없어 연령 대조는 unknown 으로 남는다
(이 스냅샷 자체가 3~9세 자발화+개월나이 자료라 밴드의 재료가 된다)."""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional

from lang_core import LanguageSample, SubjectProfile, analyze

from app.core.config import get_settings
from app.models import ChildLanguageSnapshot

MAX_EVENTS = 10
METRIC_KEYS = (
    "mlu_w",
    "total_eojeol",
    "n_utterances",
    "mattr",
    "connective_count",
    "dominant_connective_share",
    "causal_count",
)
HOST = "storyseed"
logger = logging.getLogger(__name__)


def age_months_from_birth(birth_year_month: date, today: Optional[date] = None) -> int:
    """개월 나이. (연*12+월) 차이, 일이 아직 안 지났으면 1 빼고, 0 미만은 0."""
    if today is None:
        today = date.today()
    months = (today.year * 12 + today.month) - (birth_year_month.year * 12 + birth_year_month.month)
    if today.day < birth_year_month.day:
        months -= 1
    return max(0, months)


def compact_record(raw: dict) -> dict:
    """raw 분석 결과를 저장용 소형 dict 로 줄인다."""
    dimensions = {
        dim: val
        for dim, val in (raw.get("dimensions") or {}).items()
        if isinstance(val, (int, float)) and not isinstance(val, bool)
    }

    gates = {
        dim: info.get("gate")
        for dim, info in (raw.get("gates") or {}).items()
        if isinstance(info, dict)
    }

    events = [
        {
            "type": ev.get("type"),
            "severity": ev.get("severity"),
            "evidence_text": ev.get("evidence_text"),
            "pos_start": ev.get("pos_start"),
            "pos_end": ev.get("pos_end"),
        }
        for ev in (raw.get("feature_events") or [])[:MAX_EVENTS]
        if isinstance(ev, dict)
    ]

    metrics = {
        key: (raw.get("metrics") or {})[key]
        for key in METRIC_KEYS
        if key in (raw.get("metrics") or {})
    }

    age_comparison = {
        dim: {"band": info.get("band"), "reason": info.get("reason")}
        for dim, info in (raw.get("age_comparison") or {}).items()
        if isinstance(info, dict)
    }

    return {
        "dimensions": dimensions,
        "gates": gates,
        "events": events,
        "metrics": metrics,
        "age_comparison": age_comparison,
        "notes": raw.get("notes") or [],
    }


def analyze_voice_note(
    db, child, voice, *, today: Optional[date] = None
) -> Optional[ChildLanguageSnapshot]:
    """음성 메모 전사를 분석해 스냅샷을 upsert 한다(commit 은 호출자 몫)."""
    if not get_settings().lang_snapshot_enabled:
        return None
    if not voice.transcript or not voice.transcript.strip():
        return None
    # 타이핑 입력 경로(s3_key_original 비어 있음)는 발화자(아동|보호자)를 저장하지 않아 아동 샘플로 못 쓴다.
    if not (voice.s3_key_original or "").strip():
        return None

    sample = LanguageSample(
        sample_id=voice.id,
        subject_ref=f"chd_{child.id[:8]}",
        host=HOST,
        text=voice.transcript,
        source="stt",
        subject_profile=SubjectProfile(
            age_months=age_months_from_birth(child.birth_year_month, today)
        ),
        register="spontaneous",
    )
    raw = analyze(sample).to_dict()
    rec = compact_record(raw)

    snap = (
        db.query(ChildLanguageSnapshot)
        .filter_by(voice_note_id=voice.id)
        .one_or_none()
    )
    if snap is not None:
        snap.engine_version = raw.get("engine_version")
        snap.age_months = age_months_from_birth(child.birth_year_month, today)
        snap.record = rec
    else:
        snap = ChildLanguageSnapshot(
            child_id=voice.child_id,
            voice_note_id=voice.id,
            engine_version=raw.get("engine_version"),
            register="spontaneous",
            age_months=age_months_from_birth(child.birth_year_month, today),
            record=rec,
        )
        db.add(snap)
    db.flush()
    return snap


def recent_records(db, child_id: str, limit: int = 10) -> list[dict]:
    """최신순 스냅샷 레코드."""
    rows = (
        db.query(ChildLanguageSnapshot)
        .filter(ChildLanguageSnapshot.child_id == child_id)
        .order_by(
            ChildLanguageSnapshot.created_at.desc(),
            ChildLanguageSnapshot.id.desc(),
        )
        .limit(limit)
        .all()
    )
    return [
        {
            "voice_note_id": row.voice_note_id,
            "age_months": row.age_months,
            "register": row.register,
            "engine_version": row.engine_version,
            "record": row.record,
        }
        for row in rows
    ]


def _mean(vals) -> Optional[float]:
    vals = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 3)


def language_profile(db, child_id: str, limit: int = 10) -> dict:
    """내부용 집계 뷰. 보호자 비노출."""
    records = recent_records(db, child_id, limit=limit)
    n_samples = len(records)

    buckets: dict[str, list[float]] = {}
    for item in records:
        for dim, val in (item.get("record") or {}).get("dimensions", {}).items():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                buckets.setdefault(dim, []).append(val)

    dimensions = {}
    for dim, vals in buckets.items():
        if not vals:
            continue
        last5 = _mean(vals[:5])
        dimensions[dim] = {
            "n": len(vals),
            "last5": last5,
            "all": _mean(vals),
        }

    return {
        "child_ref": f"chd_{child_id[:8]}",
        "n_samples": n_samples,
        "dimensions": dimensions,
        "note": "내부용·보호자 비노출. 자발화 연령 밴드가 없어 연령 대조 없음. 난이도 점수와 합산 금지.",
    }
def snapshot_safely(db, child, voice, fn=analyze_voice_note) -> Optional[ChildLanguageSnapshot]:
    """SAVEPOINT 안에서 fn 을 실행한다. 분석·flush 가 실패해도 바깥 트랜잭션(전사·이해 결과)은 살아남고,
    세션이 롤백 대기 상태에 빠지지 않는다. 실패는 경고 로그만."""
    try:
        with db.begin_nested():
            return fn(db, child, voice)
    except Exception:  # noqa: BLE001 — 부가 분석이 본 파이프라인을 막지 않는다
        logger.warning("언어 스냅샷 실패(파이프라인은 계속) voice_note=%s", getattr(voice, "id", None), exc_info=True)
        return None
