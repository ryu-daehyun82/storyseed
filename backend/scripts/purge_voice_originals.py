#!/usr/bin/env python3
"""음성 원본 90일 보존기한 파기 배치 (설계서 ② §12). cron 예: 0 4 * * * .venv/bin/python scripts/purge_voice_originals.py"""

import argparse
import sys
from pathlib import Path

# app 패키지 import를 위해 프로젝트 루트를 sys.path에 추가
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.db import SessionLocal
from app.core.storage import get_storage
from app.services.privacy import purge_expired_voice_originals
from app.core.logging import setup_logging


def main() -> None:
    parser = argparse.ArgumentParser(description="음성 원본 보존기한 파기 배치")
    parser.add_argument("--dry-run", action="store_true", help="삭제 없이 대상 건수만 출력")
    parser.add_argument("--retention-days", type=int, default=90, help="보존 기한(일)")
    args = parser.parse_args()

    setup_logging()

    db = SessionLocal()
    try:
        count = purge_expired_voice_originals(
            db,
            get_storage(),
            retention_days=args.retention_days,
            dry_run=args.dry_run,
        )
    finally:
        db.close()

    if args.dry_run:
        print(f"[dry-run] purge 대상 voice originals: {count}건")
    else:
        print(f"purged voice originals: {count}건")


if __name__ == "__main__":
    main()
