"""원화 보정 파이프라인 배선 테스트 (전부 목 엔진, 실제 이미지 API 호출 없음)."""
import asyncio
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.engines.illustration import (
    EnhanceFailedError,
    artwork_style_ref_key,
    get_enhanced_key,
    resolve_artwork_mode,
)
from app.models import Base, Character, Child, ChildProfile, StoryBible, User
from app.models.creation import Artwork, Project
from app.models.story import Illustration, Story, StoryPage
from app.workers import handlers
from app.workers.pipeline import create_job
from tests.test_handlers import FakeStorage, _png_bytes, fake_understand_artwork


@pytest.fixture
def db_session():
    """인메모리 SQLite 세션."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def make_world(db, *, n_artworks=2, artwork_mode=None, tag="w"):
    """원화 n장을 가진 프로젝트를 만든다."""
    user = User(email=f"enh_{tag}@test.com", display_name="p")
    db.add(user)
    db.flush()

    child = Child(user_id=user.id, nickname="새싹이", birth_year_month=date(2020, 6, 1))
    db.add(child)
    db.flush()

    profile = ChildProfile(
        child_id=child.id, approval_mode=True, tts_voice_pref="warm_female", language="ko"
    )
    db.add(profile)
    db.flush()

    bible = StoryBible(child_id=child.id, version=1)
    db.add(bible)
    db.flush()

    character = Character(
        story_bible_id=bible.id,
        name="핑핑",
        kind="creature",
        canonical_desc={"immutable": {"species": "공룡"}, "mutable": {}},
        status="active",
        ref_image_s3_keys=None,
    )
    db.add(character)
    db.flush()

    options = {"artwork_mode": artwork_mode} if artwork_mode else {}
    project = Project(
        child_id=child.id, title_hint="핑핑", target_page_count=3, options=options
    )
    db.add(project)
    db.flush()

    storage = FakeStorage()
    for i in range(n_artworks):
        key = f"originals/{tag}_a{i}.png"
        storage.put_original(key, _png_bytes(), "image/png")
        artwork = Artwork(
            project_id=project.id,
            child_id=child.id,
            s3_key_original=key,
            s3_key_normalized=None,
            content_hash=f"h{tag}{i}",
            width=64,
            height=64,
        )
        db.add(artwork)
        db.flush()

    db.commit()
    return (project, child, character, storage)


def test_enhance_called_once_per_artwork(db_session):
    """원화 장수만큼 보정이 호출되고 각 원화의 style_fingerprint가 전달된다."""
    project, child, character, storage = make_world(db_session, n_artworks=2)
    job = create_job(db_session, project.id)

    calls = []

    async def fake_enhance(db, storage, artwork, *, child_id, budget, style_fp=None, character_hints=None):
        calls.append({"artwork_id": artwork.id, "style_fp": style_fp})
        key = f"derived/{child_id}/artworks/{artwork.id}/enhanced.png"
        storage.put_derived(key, _png_bytes(), "image/png")
        understanding = dict(artwork.understanding or {})
        understanding["enhanced_key"] = key
        artwork.understanding = understanding
        db.add(artwork)
        db.flush()
        return key

    out = asyncio.run(
        handlers.understanding_handler(
            db_session, job, {}, storage=storage,
            understand_artwork_fn=fake_understand_artwork,
            enhance_fn=fake_enhance,
        )
    )

    assert len(calls) == 2
    assert out["enhanced_count"] == 2
    assert len({c["artwork_id"] for c in calls}) == 2
    for c in calls:
        assert c["style_fp"] == {"medium": "crayon"}

    db_session.expire_all()
    artworks = db_session.query(Artwork).filter_by(project_id=project.id).all()
    for artwork in artworks:
        assert "enhanced_key" in (artwork.understanding or {})


def test_enhance_failure_falls_back_to_original(db_session):
    """보정 실패는 잡을 죽이지 않고 원본으로 폴백한다."""
    project, child, character, storage = make_world(db_session, n_artworks=2)
    job = create_job(db_session, project.id)

    async def fake_enhance_fail(db, storage, artwork, *, child_id, budget, style_fp=None, character_hints=None):
        raise EnhanceFailedError("boom — 호출자는 원본 이미지로 폴백하세요")

    out = asyncio.run(
        handlers.understanding_handler(
            db_session, job, {}, storage=storage,
            understand_artwork_fn=fake_understand_artwork,
            enhance_fn=fake_enhance_fail,
        )
    )

    assert out["enhanced_count"] == 0
    assert len(out["artwork_analyses"]) == 2

    db_session.expire_all()
    artworks = db_session.query(Artwork).filter_by(project_id=project.id).all()
    for artwork in artworks:
        assert "enhanced_key" not in (artwork.understanding or {})


def _add_story(db, project, *, text="핑핑이 뛰어놀았어요"):
    """illustration/layout 단계가 요구하는 Story + StoryPage 1장을 만든다."""
    story = Story(
        project_id=project.id,
        title="핑핑의 모험",
        synopsis="핑핑이의 하루",
        full_text=text,
        language="ko",
    )
    db.add(story)
    db.flush()
    page = StoryPage(
        story_id=story.id,
        page_no=1,
        text=text,
        scene_brief={"characters": ["핑핑"], "setting": "풀밭", "action": "뛴다"},
        emotion_tag="기쁨",
    )
    db.add(page)
    db.flush()
    db.commit()
    return story, page


UNDERSTANDING_CTX = {"UNDERSTANDING": {"artwork_analysis": {"style_fingerprint": {"medium": "crayon"}}}}


def test_character_sheet_from_artwork_when_available(db_session):
    """원화가 있으면 아이 그림 기반 시트를 먼저 쓴다."""
    project, child, character, storage = make_world(db_session, n_artworks=2, tag="sheet_yes")
    story, page = _add_story(db_session, project)
    job = create_job(db_session, project.id)

    sheet_calls = []

    async def fake_sheet_from_artwork(db, storage, character, artwork, *, child_id, budget):
        sheet_calls.append({"character_id": character.id, "artwork_id": artwork.id})
        key = f"derived/{child_id}/sheets/{character.id}/front.png"
        storage.put_derived(key, _png_bytes(), "image/png")
        character.ref_image_s3_keys = [key]
        db.add(character)
        db.flush()
        return [key]

    async def fake_gen(prompt, *, size="1024x1024", quality="low"):
        return _png_bytes()

    out = asyncio.run(
        handlers.illustration_handler(
            db_session,
            job,
            UNDERSTANDING_CTX,
            storage=storage,
            gen_fn=fake_gen,
            sheet_from_artwork_fn=fake_sheet_from_artwork,
        )
    )

    assert len(sheet_calls) == 1
    assert out["sheet_count"] == 1

    first_artwork = (
        db_session.query(Artwork)
        .filter_by(project_id=project.id)
        .order_by(Artwork.created_at.asc(), Artwork.id.asc())
        .first()
    )
    assert sheet_calls[0]["artwork_id"] == first_artwork.id


def test_character_sheet_text_path_without_artwork(db_session):
    """원화가 없으면 기존 텍스트 기반 3종 시트 경로를 유지한다."""
    project, child, character, storage = make_world(db_session, n_artworks=0, tag="sheet_no")
    story, page = _add_story(db_session, project)
    job = create_job(db_session, project.id)

    sheet_calls = []

    async def fake_sheet_from_artwork(db, storage, character, artwork, *, child_id, budget):
        sheet_calls.append({"character_id": character.id, "artwork_id": artwork.id})
        return []

    async def fake_gen(prompt, *, size="1024x1024", quality="low"):
        return _png_bytes()

    out = asyncio.run(
        handlers.illustration_handler(
            db_session,
            job,
            UNDERSTANDING_CTX,
            storage=storage,
            gen_fn=fake_gen,
            sheet_from_artwork_fn=fake_sheet_from_artwork,
        )
    )

    assert sheet_calls == []
    assert out["sheet_count"] == 3


def test_extra_ref_keys_and_mode_selection(db_session, monkeypatch):
    """보정본 키가 삽화 스타일 참조로 전달되고, 모드별 선택 규칙이 맞다."""
    project, child, character, storage = make_world(db_session, n_artworks=2, tag="refs")
    story, page = _add_story(db_session, project)
    job = create_job(db_session, project.id)

    artworks = (
        db_session.query(Artwork)
        .filter_by(project_id=project.id)
        .order_by(Artwork.created_at.asc(), Artwork.id.asc())
        .all()
    )
    enhanced_keys = []
    for artwork in artworks:
        key = f"derived/{child.id}/artworks/{artwork.id}/enhanced.png"
        storage.put_derived(key, _png_bytes((10, 20, 30)), "image/png")
        artwork.understanding = {"enhanced_key": key}
        db_session.add(artwork)
        enhanced_keys.append(key)
    db_session.flush()
    db_session.commit()

    captured = {}

    async def fake_render(storage, page, characters, style_fp, *, child_id, budget, preview=True, extra_ref_keys=None, gen=None, gen_refs=None):
        """렌더링 결과를 dict로 반환하고 extra_ref_keys를 캡처한다."""
        captured["extra_ref_keys"] = extra_ref_keys
        return {"page": page, "child_id": child_id}

    def fake_persist(db, storage, rendered):
        """렌더링된 dict를 받아 Illustration 행을 생성하고 저장한다."""
        page = rendered["page"]
        child_id = rendered["child_id"]
        ill = Illustration(
            story_page_id=page.id,
            s3_key=f"derived/{child_id}/ill/{page.id}.png",
            is_current=True,
            version=1,
            provider="fake",
        )
        storage.put_derived(ill.s3_key, _png_bytes(), "image/png")
        db.add(ill)
        db.flush()
        return ill

    monkeypatch.setattr(handlers, "render_page_illustration", fake_render)
    monkeypatch.setattr(handlers, "persist_page_illustration", fake_persist)

    async def fake_sheet_from_artwork(db, storage, character, artwork, *, child_id, budget):
        return []

    async def fake_gen(prompt, *, size="1024x1024", quality="low"):
        return _png_bytes()

    asyncio.run(
        handlers.illustration_handler(
            db_session,
            job,
            UNDERSTANDING_CTX,
            storage=storage,
            gen_fn=fake_gen,
            sheet_from_artwork_fn=fake_sheet_from_artwork,
        )
    )

    assert set(captured["extra_ref_keys"]) == set(enhanced_keys)

    first = artworks[0]
    assert resolve_artwork_mode(None) == "both"
    assert resolve_artwork_mode("garbage") == "both"
    assert get_enhanced_key(first) == enhanced_keys[0]
    assert artwork_style_ref_key(first, "preserve") is None
    assert artwork_style_ref_key(first, "enhance") == enhanced_keys[0]
    assert artwork_style_ref_key(first, "both") == enhanced_keys[0]
