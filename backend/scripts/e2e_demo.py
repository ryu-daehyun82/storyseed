"""실제 AI 전체 E2E 데모 — arq/redis 없이 run_job 직접 호출.

그림(Pillow 생성) + 음성(실 TTS 생성, transcript 미기록 → Whisper 실호출 경로 검증)으로
데모 프로젝트를 만들고 7단계 파이프라인을 실 AI(gpt-4o/Whisper/gpt-image-1/TTS)로 완주한다.
MinIO가 없으면 인메모리 스토리지로 자동 대체한다.
"""
import sys
import os
import io
import asyncio
import hashlib
import json
from pathlib import Path
from functools import partial

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))
os.chdir(BACKEND_ROOT)  # .env 로드 (pydantic-settings env_file=".env")

from PIL import Image, ImageDraw

from app.core.db import SessionLocal
import app.core.storage as storage_mod
from app.core.storage import Storage, artwork_original_key, artwork_derived_key, voice_original_key
from app.models import User, Child, ChildProfile
from app.models.creation import Project, Artwork, VoiceNote
from app.models.story import Story, StoryPage, Book
from app.models.ops import JobStep
from app.workers.pipeline import create_job, run_job, register_handler
from app.workers.events import InMemoryEventBus
from app.workers import handlers as H
from app.engines.tts import synthesize
from scripts.seed import seed_database


class InMemoryStorage:
    """MinIO 없이 사용하는 인메모리 스토리지"""
    def __init__(self):
        self.store = {}

    def put_original(self, key, data, content_type):
        self.store[key] = data
        return key

    def put_derived(self, key, data, content_type):
        self.store[key] = data
        return key

    def get_bytes(self, key):
        return self.store[key]

    def presigned_get_url(self, key, expires_seconds=600):
        return f"memory://{key}"

    def ensure_bucket(self):
        pass

    def delete_derived(self, key):
        self.store.pop(key, None)

    def purge_original(self, key):
        self.store.pop(key, None)


def pick_storage():
    try:
        s = Storage()
        s.ensure_bucket()
        print("[E2E] MinIO 사용")
        return s
    except Exception as e:
        print(f"[E2E] MinIO 불가({type(e).__name__}) → 인메모리 스토리지 사용")
        mem = InMemoryStorage()
        storage_mod._storage = mem  # 모듈 싱글톤 교체 → handlers의 기본 get_storage()도 mem 반환
        return mem


def make_artwork_png() -> bytes:
    """1024x1024 보라 공룡(핑핑)풍 도형 이미지 생성"""
    img = Image.new("RGB", (1024, 1024), (235, 247, 235))
    draw = ImageDraw.Draw(img)

    # 몸통 (보라색 타원)
    draw.ellipse((300, 450, 750, 900), fill=(150, 80, 200))
    # 머리 (보라색 원)
    draw.ellipse((600, 300, 850, 550), fill=(150, 80, 200))
    # 뿔 (삼각형 두 개)
    draw.polygon([(620, 310), (650, 220), (680, 300)], fill=(150, 80, 200))
    draw.polygon([(770, 310), (800, 220), (830, 300)], fill=(150, 80, 200))
    # 눈 (흰 원 + 검은 동공)
    draw.ellipse((660, 370, 700, 410), fill=(255, 255, 255))
    draw.ellipse((760, 370, 800, 410), fill=(255, 255, 255))
    draw.ellipse((675, 380, 695, 400), fill=(0, 0, 0))
    draw.ellipse((775, 380, 795, 400), fill=(0, 0, 0))
    # 딸기 (빨간 원 + 초록 잎)
    draw.ellipse((150, 700, 260, 810), fill=(220, 40, 60))
    draw.polygon([(190, 700), (205, 650), (220, 700)], fill=(40, 180, 60))
    draw.polygon([(170, 700), (185, 660), (200, 700)], fill=(40, 180, 60))
    draw.polygon([(210, 700), (225, 660), (240, 700)], fill=(40, 180, 60))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def main():
    # 1. 시드 데이터 생성 (멱등)
    seed_database()

    db = SessionLocal()
    try:
        # 2. 데모 사용자/아이/프로필 조회
        user = db.query(User).filter(User.email == "demo@storyseed.dev").first()
        child = db.query(Child).filter(Child.user_id == user.id, Child.nickname == "새싹이").first()
        profile = db.get(ChildProfile, child.id)
        print(f"[E2E] 아이={child.nickname}, voice={profile.tts_voice_pref}, approval_mode={profile.approval_mode}")

        # 3. 시드 캐릭터 canonical_desc 정규화 (immutable/mutable 분리)
        from app.models import StoryBible, Character
        bible = db.query(StoryBible).filter(StoryBible.child_id == child.id).first()
        ping = db.query(Character).filter(
            Character.story_bible_id == bible.id,
            Character.name == "핑핑"
        ).first()
        if ping and "immutable" not in (ping.canonical_desc or {}):
            cd = ping.canonical_desc or {}
            ping.canonical_desc = {
                "immutable": {k: cd[k] for k in ("species", "color", "visual") if k in cd},
                "mutable": {k: v for k, v in cd.items() if k not in ("species", "color", "visual")}
            }
            db.commit()
            print("[E2E] 캐릭터 설명을 immutable/mutable로 정규화함")

        # 4. 스토리지 선택
        storage = pick_storage()

        # 5. 프로젝트 생성 (비용 절제: 목표 페이지 축소)
        project = Project(
            child_id=child.id,
            title_hint="핑핑과 딸기",
            status="draft",
            target_page_count=6,
            options={}
        )
        db.add(project)
        db.flush()
        print(f"[E2E] 프로젝트 생성: id={project.id}")

        # 6. 아트워크 생성 및 업로드
        png = make_artwork_png()
        h = hashlib.sha256(png).hexdigest()
        artwork = Artwork(
            project_id=project.id,
            child_id=child.id,
            s3_key_original="",
            content_hash=h,
            width=1024,
            height=1024
        )
        db.add(artwork)
        db.flush()

        okey = artwork_original_key(child.id, artwork.id, "png")
        nkey = artwork_derived_key(child.id, artwork.id, "normalized", "png")
        storage.put_original(okey, png, "image/png")
        storage.put_derived(nkey, png, "image/png")
        artwork.s3_key_original = okey
        artwork.s3_key_normalized = nkey
        print(f"[E2E] 아트워크 생성/업로드: id={artwork.id}")

        # 7. 음성 생성 (실 OpenAI TTS; transcript는 None → Whisper 실호출 경로 검증)
        print("[E2E] TTS로 데모 음성 생성 중...")
        audio = await synthesize("핑핑이가 딸기를 먹고 무서워했어요", "warm_female", 1.0)
        note = VoiceNote(
            project_id=project.id,
            child_id=child.id,
            s3_key_original="",
            duration_seconds=4,
            transcript=None
        )
        db.add(note)
        db.flush()

        vkey = voice_original_key(child.id, note.id, "mp3")
        storage.put_original(vkey, audio, "audio/mpeg")
        note.s3_key_original = vkey
        db.commit()
        print(f"[E2E] 음성 생성/업로드: id={note.id}, bytes={len(audio)}")

        # 8. 실핸들러 등록 (+삽화 예산 여유: 12~15페이지 + 시트 3장 대비)
        H.register_all()
        register_handler("ILLUSTRATION", partial(H.illustration_handler, max_images=18))

        # 9. 잡 생성 및 실행
        job = create_job(db, project.id, kind="full")
        print(f"[E2E] job={job.id} 파이프라인 시작 (실 AI 호출)")

        result = await run_job(db, job.id, InMemoryEventBus())

        # 10. 리포트 출력
        steps = db.query(JobStep).filter(
            JobStep.job_id == job.id
        ).order_by(JobStep.started_at, JobStep.attempt).all()

        print("\n== 단계별 결과 ==")
        for s in steps:
            cost = (s.output_ref or {}).get("cost_usd") if isinstance(s.output_ref, dict) else None
            cost_val = cost if cost is not None else 0
            print(f"{s.step_name:<14} {s.status:<7} attempt={s.attempt} {(s.latency_ms or 0)/1000:.1f}s cost=${cost_val:.4f}")

        db.refresh(job)
        print("\n== 총계 ==")
        print(f"상태: {job.status}, 총비용: ${float(job.total_cost_usd or 0):.4f}")
        if job.started_at and job.finished_at:
            elapsed = (job.finished_at - job.started_at).total_seconds()
            print(f"총 소요시간: {elapsed:.1f}초")

        if result.status == "DONE":
            book = db.query(Book).filter(Book.project_id == project.id).first()
            story = db.query(Story).filter(Story.project_id == project.id).first()
            page_cnt = db.query(StoryPage).filter(StoryPage.story_id == story.id).count() if story else 0

            voice = db.query(VoiceNote).filter(
                VoiceNote.project_id == project.id
            ).order_by(VoiceNote.id.desc()).first()

            print("\n== 결과 ==")
            print(f"책 제목: {book.title if book else 'N/A'}")
            print(f"책 상태: {book.status if book else 'N/A'}")
            print(f"표지 키: {book.cover_s3_key if book else 'N/A'}")
            print(f"책 페이지 수: {book.page_count if book else 0}")
            print(f"본문 페이지 수: {page_cnt}")

            if story:
                print(f"validator rewrite_count: {story.rewrite_count}")
            if voice:
                print(f"Whisper transcript: {voice.transcript}")
        else:
            print("\n== 실패 정보 ==")
            print(f"Error code: {job.error_code}")
            print(f"Error detail: {json.dumps(job.error_detail, ensure_ascii=False, indent=2)}")

    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
