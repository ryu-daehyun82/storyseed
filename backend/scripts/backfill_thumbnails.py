#!/usr/bin/env python3
"""기존 삽화·원화·표지에 대한 썸네일 백필 배치.

신규 생성 경로(illustration/layout/artworks 업로드)는 이미 WebP 썸네일을 만든다.
이 스크립트는 그 이전에 만들어진 기존 항목(s3_key_thumb IS NULL, 표지는 형제 키 없음)에
대해서만 썸네일을 추가로 생성한다. 원본은 절대 건드리지 않고(get_bytes 읽기만),
새 파생 키로만 쓴다(put_derived). 재실행 가능(idempotent)하다.

예: .venv/bin/python scripts/backfill_thumbnails.py --dry-run
    .venv/bin/python scripts/backfill_thumbnails.py --kind all
"""

import argparse
import logging
import sys
import time
from pathlib import Path
from typing import Optional

# app 패키지 import를 위해 프로젝트 루트를 sys.path에 추가
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.db import SessionLocal
from app.core.storage import get_storage, artwork_derived_key
from app.core.imaging import make_thumb_bytes, thumb_key_for, WEBP_CONTENT_TYPE
from app.core.logging import setup_logging
from app.models import Illustration, Artwork, Book

logger = logging.getLogger("backfill_thumbnails")

COMMIT_INTERVAL = 25
PROGRESS_INTERVAL = 25


def process_illustrations(db, storage, limit: Optional[int], dry_run: bool) -> dict:
    """썸네일이 없는 삽화(s3_key_thumb IS NULL)에 대해 형제 키 썸네일을 생성한다."""
    stats = {"attempted": 0, "succeeded": 0, "skipped": 0, "failed": 0}
    failures = []

    query = db.query(Illustration).filter(Illustration.s3_key_thumb.is_(None))
    if limit:
        query = query.limit(limit)

    rows = query.all()
    total = len(rows)
    logger.info("🎯 [백필] 삽화 대상 %d건", total)

    for idx, row in enumerate(rows, 1):
        stats["attempted"] += 1
        try:
            thumb_key = thumb_key_for(row.s3_key)
            if dry_run:
                stats["succeeded"] += 1
            else:
                source = storage.get_bytes(row.s3_key)
                thumb = make_thumb_bytes(source)
                storage.put_derived(thumb_key, thumb, WEBP_CONTENT_TYPE)
                row.s3_key_thumb = thumb_key
                stats["succeeded"] += 1
                if idx % COMMIT_INTERVAL == 0:
                    db.commit()
        except Exception as exc:  # noqa: BLE001 — 개별 실패는 건너뛰고 계속
            stats["failed"] += 1
            failures.append(("illustration", row.id, str(exc)))
            logger.warning("⚠️ 삽화 %s 실패: %s", row.id, exc)

        if idx % PROGRESS_INTERVAL == 0 or idx == total:
            logger.info("🎯 [백필] 삽화 %d/%d", idx, total)

    if not dry_run and total > 0:
        db.commit()

    return {**stats, "failures": failures, "total": total}


def process_artworks(db, storage, limit: Optional[int], dry_run: bool) -> dict:
    """썸네일이 없는 원화(s3_key_thumb IS NULL)에 대해 정규화본 기준 썸네일을 생성한다."""
    stats = {"attempted": 0, "succeeded": 0, "skipped": 0, "failed": 0}
    failures = []

    query = db.query(Artwork).filter(
        Artwork.s3_key_thumb.is_(None),
        Artwork.deleted_at.is_(None),
    )
    if limit:
        query = query.limit(limit)

    rows = query.all()
    total = len(rows)
    logger.info("🎯 [백필] 원화 대상 %d건", total)

    for idx, row in enumerate(rows, 1):
        stats["attempted"] += 1
        try:
            source_key = row.s3_key_normalized or row.s3_key_original
            if not source_key:
                stats["skipped"] += 1
                continue

            thumb_key = artwork_derived_key(row.child_id, row.id, "thumb", "webp")
            if dry_run:
                stats["succeeded"] += 1
            else:
                source = storage.get_bytes(source_key)
                thumb = make_thumb_bytes(source)
                storage.put_derived(thumb_key, thumb, WEBP_CONTENT_TYPE)
                row.s3_key_thumb = thumb_key
                stats["succeeded"] += 1
                if idx % COMMIT_INTERVAL == 0:
                    db.commit()
        except Exception as exc:  # noqa: BLE001
            stats["failed"] += 1
            failures.append(("artwork", row.id, str(exc)))
            logger.warning("⚠️ 원화 %s 실패: %s", row.id, exc)

        if idx % PROGRESS_INTERVAL == 0 or idx == total:
            logger.info("🎯 [백필] 원화 %d/%d", idx, total)

    if not dry_run and total > 0:
        db.commit()

    return {**stats, "failures": failures, "total": total}


def process_covers(db, storage, limit: Optional[int], dry_run: bool) -> dict:
    """표지에 대해 형제 키(cover.png/webp → cover_thumb.webp) 썸네일을 생성한다.

    표지 썸네일은 DB 컬럼이 없어 형제 키 규약만으로 존재를 판단한다.
    이미 cover_thumb.webp가 있으면 건너뛰어 재실행 가능하다.
    """
    stats = {"attempted": 0, "succeeded": 0, "skipped": 0, "failed": 0}
    failures = []

    query = db.query(Book).filter(
        Book.deleted_at.is_(None),
        Book.cover_s3_key.isnot(None),
    )
    if limit:
        query = query.limit(limit)

    rows = query.all()
    total = len(rows)
    logger.info("🎯 [백필] 표지 대상 %d건", total)

    for idx, row in enumerate(rows, 1):
        stats["attempted"] += 1
        try:
            thumb_key = thumb_key_for(row.cover_s3_key)
            # 이미 존재하면 건너뛴다(재실행 가능). 컬럼이 없어 스토리지 존재로 판단.
            try:
                storage.get_bytes(thumb_key)
                stats["skipped"] += 1
                continue
            except Exception:
                pass  # 없음 → 생성한다

            if dry_run:
                stats["succeeded"] += 1
            else:
                source = storage.get_bytes(row.cover_s3_key)
                thumb = make_thumb_bytes(source)
                storage.put_derived(thumb_key, thumb, WEBP_CONTENT_TYPE)
                stats["succeeded"] += 1
        except Exception as exc:  # noqa: BLE001
            stats["failed"] += 1
            failures.append(("cover", row.id, str(exc)))
            logger.warning("⚠️ 표지 %s 실패: %s", row.id, exc)

        if idx % PROGRESS_INTERVAL == 0 or idx == total:
            logger.info("🎯 [백필] 표지 %d/%d", idx, total)

    return {**stats, "failures": failures, "total": total}


def main() -> None:
    parser = argparse.ArgumentParser(description="기존 썸네일 백필 배치")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="쓰지 않고 대상 건수만 계산해 출력한다",
    )
    parser.add_argument(
        "--kind",
        choices=["illustrations", "artworks", "covers", "all"],
        default="all",
        help="백필 대상 종류",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="종류별 처리 상한(테스트용)",
    )
    args = parser.parse_args()

    setup_logging()
    logger.info("🎯 [백필] 시작 (dry_run=%s, kind=%s)", args.dry_run, args.kind)

    storage = get_storage()
    db = SessionLocal()
    try:
        start = time.time()
        all_failures = []
        summaries: dict[str, dict] = {}

        if args.kind in ("illustrations", "all"):
            summaries["illustrations"] = process_illustrations(
                db, storage, args.limit, args.dry_run
            )
            all_failures.extend(summaries["illustrations"]["failures"])

        if args.kind in ("artworks", "all"):
            summaries["artworks"] = process_artworks(
                db, storage, args.limit, args.dry_run
            )
            all_failures.extend(summaries["artworks"]["failures"])

        if args.kind in ("covers", "all"):
            summaries["covers"] = process_covers(
                db, storage, args.limit, args.dry_run
            )
            all_failures.extend(summaries["covers"]["failures"])

        elapsed = time.time() - start

        logger.info("=" * 60)
        logger.info("📊 [백필] 요약%s", " (DRY-RUN)" if args.dry_run else "")
        for kind, s in summaries.items():
            logger.info(
                "  %s: 대상=%d 시도=%d 성공=%d 건너뜀=%d 실패=%d",
                kind,
                s["total"],
                s["attempted"],
                s["succeeded"],
                s["skipped"],
                s["failed"],
            )
        logger.info("⏱️  소요: %.2f초", elapsed)

        if all_failures:
            logger.warning("⚠️ 실패 목록 (%d건):", len(all_failures))
            for kind, item_id, error in all_failures:
                logger.warning("  %s id=%s: %s", kind, item_id, error)

        logger.info("✅ [백필] 완료")
    finally:
        db.close()


if __name__ == "__main__":
    main()
