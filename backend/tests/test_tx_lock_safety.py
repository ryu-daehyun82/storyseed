"""긴 외부 호출 구간에 SQLite 쓰기 트랜잭션을 물고 있지 않은지 검증한다."""
import io
from datetime import date
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, User, Child, ChildProfile, StoryBible, Character
from app.models.creation import Project
from app.models.story import Story, StoryPage
from app.models.ops import GenerationJob
from app.workers import handlers


def _png_bytes(color=(200, 120, 255)):
    img = Image.new("RGB", (64, 64), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeStorage:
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
        return f"http://fake/{key}"


@pytest.fixture
def db_session(tmp_path):
    """파일 기반 SQLite — 트랜잭션 상태가 실제와 같아야 한다(:memory: 아님)."""
    engine = create_engine(
        f"sqlite:///{tmp_path}/tx.db",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        bind=engine,
    )
    session = Session()
    yield session
    session.close()


@pytest.fixture
def world_with_story(db_session):
    """검증된 이야기까지 준비된 세계(원화 없음 → 텍스트 캐릭터 시트 경로)."""
    user = User(email=f"tx_{uuid4().hex[:8]}@test.com", display_name="Parent")
    db_session.add(user)
    db_session.flush()

    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db_session.add(child)
    db_session.flush()

    db_session.add(ChildProfile(child_id=child.id, approval_mode=True, tts_voice_pref="warm_female", language="ko"))
    db_session.flush()

    bible = StoryBible(child_id=child.id, version=1)
    db_session.add(bible)
    db_session.flush()

    character = Character(
        story_bible_id=bible.id,
        name="핑핑",
        kind="creature",
        canonical_desc={"immutable": {"species": "공룡", "color": "보라색"}, "mutable": {"likes": "딸기"}},
        status="active",
        ref_image_s3_keys=None,
    )
    db_session.add(character)
    db_session.flush()

    project = Project(child_id=child.id, title_hint="핑핑", target_page_count=3)
    db_session.add(project)
    db_session.flush()

    story = Story(
        project_id=project.id,
        title="핑핑과 딸기",
        synopsis="s",
        full_text="t",
        language="ko",
        validator_report={},
        validator_passed=True,
        rewrite_count=0,
        llm_model="fake",
    )
    db_session.add(story)
    db_session.flush()

    for i in range(1, 4):
        db_session.add(
            StoryPage(
                story_id=story.id,
                page_no=i,
                text=f"핑핑 이야기 {i}",
                scene_brief={"description": f"장면 {i}"},
                emotion_tag="기쁨",
            )
        )
    db_session.flush()

    job = GenerationJob(project_id=project.id, status="QUEUED", total_cost_usd=0.0)
    db_session.add(job)
    db_session.commit()

    return {"job": job, "child": child, "character": character, "story": story}


@pytest.mark.asyncio
async def test_no_open_transaction_during_image_calls(db_session, world_with_story):
    """이미지 API를 기다리는 동안 쓰기 트랜잭션이 열려 있으면 안 된다."""
    job = world_with_story["job"]
    seen = []

    async def fake_gen(prompt, *, size="1024x1024", quality="low"):
        seen.append(db_session.in_transaction())
        return _png_bytes()

    ctx = {
        "UNDERSTANDING": {
            "artwork_analysis": {"style_fingerprint": {"medium": "crayon"}},
            "protagonist": None,
        }
    }

    await handlers.illustration_handler(
        db_session,
        job,
        ctx,
        storage=FakeStorage(),
        gen_fn=fake_gen,
        sheet_from_artwork_fn=None,
    )

    assert seen, "이미지 생성이 한 번도 호출되지 않았다"
    assert all(flag is False for flag in seen), f"이미지 API 대기 중에 트랜잭션이 열려 있었다: {seen}"


@pytest.mark.asyncio
async def test_no_open_transaction_during_tts_calls(db_session, world_with_story):
    """TTS API를 기다리는 동안 쓰기 트랜잭션이 열려 있으면 안 된다."""
    job = world_with_story["job"]
    seen = []

    async def fake_synth(text, voice_preset, speed):
        seen.append(db_session.in_transaction())
        return b"fake-mp3"

    await handlers.audio_handler(
        db_session,
        job,
        {},
        storage=FakeStorage(),
        synth_fn=fake_synth,
    )

    assert seen, "TTS 합성이 한 번도 호출되지 않았다"
    assert all(flag is False for flag in seen), f"TTS API 대기 중에 트랜잭션이 열려 있었다: {seen}"


@pytest.mark.asyncio
async def test_release_lock_before_commits_first(db_session, world_with_story):
    """_release_lock_before 는 외부 호출 직전에 커밋해 락을 놓는다."""
    job = world_with_story["job"]

    job.total_cost_usd = 1.5
    db_session.flush()
    assert db_session.in_transaction() is True, "쓰기 트랜잭션이 열리지 않았다"

    async def check_no_tx():
        if db_session.in_transaction():
            raise AssertionError("외부 호출 시점에 트랜잭션이 아직 열려 있다")
        return "ok"

    wrapped = handlers._release_lock_before(db_session, check_no_tx)
    assert await wrapped() == "ok"
