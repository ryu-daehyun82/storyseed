import hashlib
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base
from app.models.story import Story, StoryPage, AudioTrack
from app.engines import tts


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def put_derived(self, key, data, content_type):
        self.objects[key] = data
        return key

    def presigned_get_url(self, key, expires_seconds=600):
        return f"https://fake.s3.amazonaws.com/{key}?expires={expires_seconds}"


@pytest.fixture
def fake_storage():
    return FakeStorage()


def make_page(db, page_no=1, text="옛날 옛적에 공룡이 살았어요.", story=None):
    if story is None:
        story = Story(
            project_id=f"proj-{page_no}",
            title=f"Story {page_no}",
            full_text=text
        )
        db.add(story)
        db.flush()

    page = StoryPage(
        story_id=story.id,
        page_no=page_no,
        text=text,
        scene_brief={}
    )
    db.add(page)
    db.flush()
    return page


class FakeSynth:
    def __init__(self):
        self.calls = []

    async def __call__(self, text, voice_preset, speed):
        self.calls.append((text, voice_preset, speed))
        return b"FAKE_MP3_BYTES"


@pytest.mark.asyncio
async def test_first_synthesis_creates_track(db_session, fake_storage):
    page = make_page(db_session)
    fake = FakeSynth()

    track = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    assert isinstance(track, AudioTrack)
    assert track.version == 1
    assert track.is_current is True
    assert track.provider == "openai-tts"
    assert track.voice_id == "warm_female"
    assert track.text_hash == tts.text_cache_hash(page.text, "warm_female", 0.85)
    assert len(fake.calls) == 1
    assert track.s3_key in fake_storage.objects
    assert fake_storage.objects[track.s3_key] == b"FAKE_MP3_BYTES"
    assert track.duration_ms > 0


@pytest.mark.asyncio
async def test_cache_hit_same_page(db_session, fake_storage):
    page = make_page(db_session)
    fake = FakeSynth()

    track1 = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    track2 = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    assert len(fake.calls) == 1
    assert track2.id == track1.id
    audio_tracks = db_session.query(AudioTrack).filter(
        AudioTrack.story_page_id == page.id
    ).all()
    assert len(audio_tracks) == 1


@pytest.mark.asyncio
async def test_cache_reuse_across_pages(db_session, fake_storage):
    story = Story(
        project_id="proj-shared",
        title="Shared Story",
        full_text="옛날 옛적에 공룡이 살았어요."
    )
    db_session.add(story)
    db_session.flush()

    page1 = make_page(db_session, page_no=1, text="옛날 옛적에 공룡이 살았어요.", story=story)
    page2 = make_page(db_session, page_no=2, text="옛날 옛적에 공룡이 살았어요.", story=story)

    fake = FakeSynth()

    track1 = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page1,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    track2 = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page2,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    assert len(fake.calls) == 1
    assert track2.id != track1.id
    assert track2.s3_key == track1.s3_key
    assert track2.story_page_id == page2.id
    assert track2.is_current is True


@pytest.mark.asyncio
async def test_text_change_creates_new_version(db_session, fake_storage):
    page = make_page(db_session)
    fake = FakeSynth()

    track1 = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    page.text = "완전히 새로운 문장이에요."
    db_session.flush()

    track2 = await tts.ensure_page_audio(
        db_session,
        fake_storage,
        page,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    assert track2.version == 2
    assert track2.is_current is True
    assert len(fake.calls) == 2

    db_session.refresh(track1)
    assert track1.is_current is False
    assert track2.s3_key != track1.s3_key


def test_speed_for_age_and_hash_unit():
    assert tts.speed_for_age(3) == 0.85
    assert tts.speed_for_age(5) == 0.85
    assert tts.speed_for_age(6) == 0.95
    assert tts.speed_for_age(7) == 0.95
    assert tts.speed_for_age(8) == 1.0
    assert tts.speed_for_age(9) == 1.0
    assert tts.speed_for_age(2) == 0.85
    assert tts.speed_for_age(12) == 1.0

    expected_hash = hashlib.sha256(
        "안녕|warm_female|0.85".encode("utf-8")
    ).hexdigest()
    assert tts.text_cache_hash("안녕", "warm_female", 0.85) == expected_hash

    hash_diff_text = tts.text_cache_hash("다른", "warm_female", 0.85)
    assert hash_diff_text != expected_hash

    hash_diff_voice = tts.text_cache_hash("안녕", "warm_male", 0.85)
    assert hash_diff_voice != expected_hash

    hash_diff_speed = tts.text_cache_hash("안녕", "warm_female", 0.95)
    assert hash_diff_speed != expected_hash

    assert tts.audio_key("c1", "t1") == "derived/c1/audio/t1.mp3"

    text_300_chars = "가" * 300
    duration_1x = tts.estimate_duration_ms(text_300_chars, 1.0)
    assert duration_1x == 60000

    duration_085x = tts.estimate_duration_ms(text_300_chars, 0.85)
    assert duration_085x > duration_1x


@pytest.mark.asyncio
async def test_unknown_voice_preset(db_session, fake_storage):
    page = make_page(db_session)
    fake = FakeSynth()

    with pytest.raises(tts.UnknownVoiceError):
        await tts.ensure_page_audio(
            db_session,
            fake_storage,
            page,
            child_id="c",
            voice_preset="robot_voice",
            age=5,
            synth=fake
        )


@pytest.mark.asyncio
async def test_synthesize_story_sequential(db_session, fake_storage):
    story = Story(
        project_id="proj-multi",
        title="Multi Page Story",
        full_text="Page 1 text. Page 2 text. Page 3 text."
    )
    db_session.add(story)
    db_session.flush()

    page1 = make_page(db_session, page_no=1, text="Page 1 text.", story=story)
    page2 = make_page(db_session, page_no=2, text="Page 2 text.", story=story)
    page3 = make_page(db_session, page_no=3, text="Page 3 text.", story=story)

    pages = [page1, page2, page3]
    fake = FakeSynth()

    tracks = await tts.synthesize_story(
        db_session,
        fake_storage,
        pages,
        child_id="child-1",
        voice_preset="warm_female",
        age=5,
        synth=fake
    )

    assert len(tracks) == 3
    assert len(fake.calls) == 3

    for i, page in enumerate(pages):
        assert fake.calls[i][0] == page.text

    for track in tracks:
        assert track.is_current is True
