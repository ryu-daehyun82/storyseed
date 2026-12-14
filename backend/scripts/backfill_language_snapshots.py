"""기존 음성 메모에 언어 스냅샷을 소급 생성한다(설계서 §4.5 — 자발화 밴드의 재료).

대상: 삭제되지 않았고 transcript 가 있고 오디오 경로가 있는(타이핑 입력 제외) 음성 메모 중 스냅샷이 없는 것.
기본은 --dry-run(세지만 쓰지 않음). --apply 로만 저장한다. 실행: backend 디렉터리에서
  .venv/bin/python scripts/backfill_language_snapshots.py [--apply] [--limit N]
마지막에 밴드 가능성 보고: 개월 구간(12개월 단위)별 스냅샷 수와 COMMIT 축별 수. 밴드는 구간당 ≥30(최소) 를 목표로 본다."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from app.core.db import SessionLocal
from app.models import Child, VoiceNote, ChildLanguageSnapshot
from app.services.language_snapshot import analyze_voice_note


def candidates(db, limit=None) -> list:
    """(child, voice) 쌍. 조건은 모듈 docstring 그대로. 스냅샷 유무는 voice_note_id 로 본다."""
    query = (
        db.query(VoiceNote)
        .filter(
            VoiceNote.deleted_at.is_(None),
            VoiceNote.transcript.isnot(None),
            VoiceNote.transcript != "",
            VoiceNote.s3_key_original != "",
        )
        .order_by(VoiceNote.id)
    )
    existing = db.query(ChildLanguageSnapshot.voice_note_id)
    query = query.filter(~VoiceNote.id.in_(existing))

    pairs = []
    for voice in query.all():
        child = db.get(Child, voice.child_id)
        if child is None:
            continue
        pairs.append((child, voice))
        if limit is not None and len(pairs) >= limit:
            break
    return pairs


def backfill(db, *, apply: bool, limit=None) -> dict:
    """{"candidates": n, "created": n, "skipped": n} — apply=False 면 analyze 를 호출하지 않고 candidates 만 센다.
    apply=True 면 analyze_voice_note 를 호출해 None 이면 skipped, 아니면 created; 50건마다 commit, 끝에 commit."""
    pairs = candidates(db, limit=limit)
    result = {"candidates": len(pairs), "created": 0, "skipped": 0}

    if not apply:
        return result

    processed = 0
    for child, voice in pairs:
        snapshot = analyze_voice_note(db, child, voice)
        if snapshot is None:
            result["skipped"] += 1
        else:
            result["created"] += 1
        processed += 1
        if processed % 50 == 0:
            db.commit()

    db.commit()
    return result


def _bucket_label(age_months) -> str:
    if age_months is None:
        return "unknown"
    lo = (age_months // 12) * 12
    return f"{lo}-{lo + 11}"


def band_report(db) -> dict:
    """{"total": n, "by_age_bucket": {"36-47": n, ...}(age_months//12*12 기준, 모르면 "unknown"),
        "commit_counts": {dim: n(gate == COMMIT 인 스냅샷 수)}, "note": "..."}"""
    snapshots = db.query(ChildLanguageSnapshot).all()

    by_age_bucket = {}
    commit_counts = {}
    for snapshot in snapshots:
        label = _bucket_label(snapshot.age_months)
        by_age_bucket[label] = by_age_bucket.get(label, 0) + 1

        record = snapshot.record or {}
        gates = record.get("gates") or {}
        if isinstance(gates, dict):
            for dim, gate in gates.items():
                if gate == "COMMIT":
                    commit_counts[dim] = commit_counts.get(dim, 0) + 1

    return {
        "total": len(snapshots),
        "by_age_bucket": by_age_bucket,
        "commit_counts": commit_counts,
        "note": "자발화 밴드는 구간당 30건 이상 쌓인 뒤에 만든다(지금은 참조 밴드 없음).",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        result = {
            "backfill": backfill(db, apply=args.apply, limit=args.limit),
            "report": band_report(db),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
