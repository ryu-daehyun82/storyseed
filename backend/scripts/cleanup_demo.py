#!/usr/bin/env python3
import sys
import shutil
from pathlib import Path
from datetime import datetime
from sqlalchemy import func
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.db import SessionLocal
from app.core.config import get_settings
from app.models import (
    Project, Artwork, VoiceNote, Story, StoryPage, Illustration, AudioTrack,
    Book, GenerationJob, JobStep, SafetyLog, Character
)

def get_empty_projects(db: Session) -> list[Project]:
    """Book, Artwork, VoiceNote가 모두 0건인 프로젝트 조회"""
    return db.query(Project).filter(
        ~Project.id.in_(db.query(Book.project_id).distinct()),
        ~Project.id.in_(db.query(Artwork.project_id).distinct()),
        ~Project.id.in_(db.query(VoiceNote.project_id).distinct()),
    ).all()

def collect_deletion_stats(db: Session, projects: list[Project]) -> dict:
    """삭제할 객체 통계 수집"""
    project_ids = [p.id for p in projects]
    if not project_ids:
        return {"projects": 0, "jobs": 0, "steps": 0, "stories": 0, "pages": 0}

    jobs = db.query(GenerationJob).filter(GenerationJob.project_id.in_(project_ids)).all()
    job_ids = [j.id for j in jobs]
    steps = db.query(JobStep).filter(JobStep.job_id.in_(job_ids)).count() if job_ids else 0
    stories = db.query(Story).filter(Story.project_id.in_(project_ids)).all()
    story_ids = [s.id for s in stories]
    pages = db.query(StoryPage).filter(StoryPage.story_id.in_(story_ids)).count() if story_ids else 0

    return {
        "projects": len(projects),
        "jobs": len(jobs),
        "steps": steps,
        "stories": len(stories),
        "pages": pages
    }

def print_preview(db: Session, projects: list[Project], stats: dict) -> None:
    """삭제 미리보기 출력"""
    print("\n[미리보기] 데모 프로젝트 정리")
    print(f"삭제 대상: 프로젝트 {stats['projects']}건")

    if projects:
        print("\n대상 프로젝트 (최대 10건):")
        for p in projects[:10]:
            title = p.title_hint or "(제목 없음)"
            print(f"  - [{p.id}] {title}")
        if len(projects) > 10:
            print(f"  ... 외 {len(projects) - 10}건")

    print(f"\n함께 삭제될 객체:")
    print(f"  - GenerationJob: {stats['jobs']}건")
    print(f"  - JobStep: {stats['steps']}건")
    print(f"  - Story: {stats['stories']}건")
    print(f"  - StoryPage: {stats['pages']}건")
    print(f"  (이미지·오디오 트랙도 함께 삭제)\n")

    books = db.query(func.count(Book.id)).scalar()
    artworks = db.query(func.count(Artwork.id)).scalar()
    voices = db.query(func.count(VoiceNote.id)).scalar()
    chars = db.query(func.count(Character.id)).scalar()
    failed_jobs = db.query(func.count(GenerationJob.id)).filter(
        GenerationJob.status == "FAILED"
    ).scalar()

    print(f"[보존] 책 {books}건, 원화 {artworks}건, 음성 {voices}건, 캐릭터 {chars}건")
    print(f"[보존] FAILED 작업 {failed_jobs}건\n")
    print("주의: 스토리지 객체(S3, 파일)는 직접 삭제하지 않습니다.")

def backup_database(db: Session) -> None:
    """SQLite 백업 수행"""
    settings = get_settings()
    db_url = settings.database_url

    if not db_url.startswith("sqlite"):
        print(f"[경고] SQLite 외 DB ({db_url.split(':')[0]}): 백업 생략\n")
        return

    db_path = db_url.replace("sqlite:///", "")
    if not Path(db_path).exists():
        return

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = f"{db_path}.bak-cleanup-{timestamp}"
    shutil.copy2(db_path, backup_path)
    print(f"[백업] {backup_path}\n")

def delete_projects(db: Session, projects: list[Project]) -> None:
    """프로젝트 및 연관 객체 삭제"""
    project_ids = [p.id for p in projects]

    jobs = db.query(GenerationJob).filter(GenerationJob.project_id.in_(project_ids)).all()
    job_ids = [j.id for j in jobs]

    if job_ids:
        db.query(SafetyLog).filter(SafetyLog.job_id.in_(job_ids)).delete(synchronize_session=False)
        db.query(JobStep).filter(JobStep.job_id.in_(job_ids)).delete(synchronize_session=False)

    stories = db.query(Story).filter(Story.project_id.in_(project_ids)).all()
    story_ids = [s.id for s in stories]

    if story_ids:
        page_ids = [row[0] for row in db.query(StoryPage.id).filter(StoryPage.story_id.in_(story_ids)).all()]
        if page_ids:
            db.query(Illustration).filter(Illustration.story_page_id.in_(page_ids)).delete(synchronize_session=False)
            db.query(AudioTrack).filter(AudioTrack.story_page_id.in_(page_ids)).delete(synchronize_session=False)
        db.query(StoryPage).filter(StoryPage.story_id.in_(story_ids)).delete(synchronize_session=False)

    db.query(GenerationJob).filter(GenerationJob.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(Story).filter(Story.project_id.in_(project_ids)).delete(synchronize_session=False)
    db.query(Project).filter(Project.id.in_(project_ids)).delete(synchronize_session=False)
    db.commit()
    print(f"[완료] {len(projects)}개 프로젝트 삭제됨")

def main():
    import argparse
    parser = argparse.ArgumentParser(description="데모 프로젝트 정리")
    parser.add_argument("--yes", action="store_true", help="확인 없이 삭제")
    parser.add_argument("--dry-run", action="store_true", help="미리보기만")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        projects = get_empty_projects(db)
        stats = collect_deletion_stats(db, projects)
        print_preview(db, projects, stats)

        if args.dry_run or not args.yes:
            return

        backup_database(db)
        delete_projects(db, projects)
    except Exception as e:
        db.rollback()
        print(f"[오류] {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        db.close()

if __name__ == "__main__":
    main()
