import base64
import io
import types
import uuid

import httpx
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base
from app.models.story import Story, StoryPage, Illustration
from app.models.bible import StoryBible, Character
from app.models.creation import Artwork
from app.engines import illustration


def _real_png(color=(10, 20, 30)) -> bytes:
    """실제로 Pillow가 열 수 있는 1x1 PNG.

    삽화 저장 경로가 WebP 재인코딩을 하므로 가짜 PNG 바이트는 더 이상 쓸 수 없다.
    """
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), color).save(buf, format="PNG")
    return buf.getvalue()


# 두 상수는 서로 달라야 한다(어느 생성기가 쓰였는지 구분하는 테스트가 있다)
ONE_PX_PNG = _real_png((10, 20, 30))


REFS_PNG = _real_png((200, 100, 50))


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def put_derived(self, key, data, content_type):
        self.objects[key] = data
        return key

    def get_bytes(self, key):
        return self.objects[key]


class FakeGen:
    def __init__(self):
        self.calls = []

    async def __call__(self, prompt, *, size="1024x1024", quality="medium"):
        self.calls.append((prompt, size, quality))
        return ONE_PX_PNG


class FakeRefsGen:
    """참조 이미지(edits) 경로용 fake."""
    def __init__(self):
        self.calls = []

    async def __call__(self, prompt, ref_images, *, size="1024x1024", quality="medium"):
        self.calls.append((prompt, list(ref_images), size, quality))
        return REFS_PNG


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def make_character(db, name="핑핑", immutable=None):
    if immutable is None:
        immutable = {"species": "공룡", "color": "보라색"}

    bible = db.query(StoryBible).filter_by(child_id="child-1").first()
    if not bible:
        bible = StoryBible(child_id="child-1")
        db.add(bible)
        db.flush()

    char = Character(
        story_bible_id=bible.id,
        name=name,
        kind="공룡",
        canonical_desc={
            "immutable": {**immutable, "visual": "뿔 2개, 둥근 눈"},
            "mutable": {}
        },
        ref_image_s3_keys=[]
    )
    db.add(char)
    db.flush()
    return char


def make_page(db, page_no=1, scene_brief=None, project_id=None):
    if scene_brief is None:
        scene_brief = {
            "description": "핑핑이 숲속에서 뛰어놀아요",
            "characters": ["핑핑"]
        }
    if project_id is None:
        project_id = f"proj-{uuid.uuid4().hex[:8]}"

    story = Story(project_id=project_id, title="Test Story", full_text="test")
    db.add(story)
    db.flush()

    page = StoryPage(
        story_id=story.id,
        page_no=page_no,
        text="page text",
        scene_brief=scene_brief
    )
    db.add(page)
    db.flush()
    return page


def test_character_visual_prompt(db_session):
    char = make_character(db_session)
    prompt = illustration.character_visual_prompt(char)
    assert "보라색 공룡" in prompt
    assert "뿔 2개, 둥근 눈" in prompt


def test_build_scene_prompt_includes_character_and_style(db_session):
    char1 = make_character(db_session, name="핑핑", immutable={"species": "공룡", "color": "보라색"})
    char2 = make_character(db_session, name="코코", immutable={"species": "토끼", "color": "하얀"})

    page = make_page(db_session, scene_brief={
        "description": "핑핑이 숲속에서 뛰어놀아요",
        "characters": ["핑핑"]
    })

    style_fp = {"line_weight": "thick", "coloring_style": "crayon"}
    prompt = illustration.build_scene_prompt(page.scene_brief, [char1, char2], style_fp=style_fp)

    assert "핑핑이 숲속에서 뛰어놀아요" in prompt
    assert "핑핑" in prompt
    assert "보라색 공룡" in prompt
    assert "굵고 자신있는 선" in prompt
    assert "크레용 질감" in prompt
    assert "따뜻한 수채화" in prompt
    assert "코코" not in prompt
    assert "하얀 토끼" not in prompt


def test_build_scene_prompt_no_characters_key_injects_all(db_session):
    char1 = make_character(db_session, name="핑핑", immutable={"species": "공룡", "color": "보라색"})
    char2 = make_character(db_session, name="코코", immutable={"species": "토끼", "color": "하얀"})

    page = make_page(db_session, scene_brief={
        "description": "숲속에서 놀아요"
    })

    prompt = illustration.build_scene_prompt(page.scene_brief, [char1, char2], style_fp=None)

    assert "핑핑" in prompt
    assert "코코" in prompt
    assert "보라색 공룡" in prompt
    assert "하얀 토끼" in prompt


def test_build_sheet_prompt(db_session):
    char = make_character(db_session)

    for view in illustration.CHARACTER_SHEET_VIEWS:
        prompt = illustration.build_sheet_prompt(char, view)
        assert "흰 배경" in prompt
        assert "캐릭터 단독" in prompt

        if view == "front":
            assert "정면" in prompt
        elif view == "side":
            assert "측면" in prompt
        elif view == "expressions":
            assert "표정" in prompt

    with pytest.raises(ValueError):
        illustration.build_sheet_prompt(char, "invalid_view")


@pytest.mark.asyncio
async def test_generate_character_sheet(db_session):
    char = make_character(db_session)
    fake_gen = FakeGen()
    fake_storage = FakeStorage()
    budget = illustration.ImageBudget(15)

    keys = await illustration.generate_character_sheet(
        db_session,
        fake_storage,
        char,
        child_id="child-1",
        budget=budget,
        gen=fake_gen
    )

    assert len(fake_gen.calls) == 3
    for prompt, size, quality in fake_gen.calls:
        assert size == illustration.PREVIEW_SIZE
        assert quality == illustration.PREVIEW_QUALITY

    expected_keys = [
        illustration.sheet_key("child-1", char.id, view)
        for view in illustration.CHARACTER_SHEET_VIEWS
    ]
    assert keys == expected_keys
    assert char.ref_image_s3_keys == expected_keys

    for key in keys:
        assert key in fake_storage.objects
        assert fake_storage.objects[key] == ONE_PX_PNG

    assert budget.remaining == 12


@pytest.mark.asyncio
async def test_generate_page_illustration_versioning(db_session):
    char = make_character(db_session)
    page = make_page(db_session)
    fake_gen = FakeGen()
    fake_refs = FakeRefsGen()
    fake_storage = FakeStorage()
    budget = illustration.ImageBudget(15)

    illust1 = await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=True,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    assert illust1.version == 1
    assert illust1.is_current is True
    assert illust1.provider == "gpt-image-1"
    assert illust1.s3_key == illustration.illustration_key("child-1", page.id, 1)
    assert illust1.gen_params["preview"] is True
    assert illust1.gen_params["size"] == illustration.PREVIEW_SIZE
    assert illust1.s3_key in fake_storage.objects

    illust2 = await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=False,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    assert illust2.version == 2
    assert illust2.is_current is True

    db_session.refresh(illust1)
    assert illust1.is_current is False

    illusts = db_session.query(Illustration).filter_by(story_page_id=page.id).all()
    assert len(illusts) == 2
    current_illusts = [i for i in illusts if i.is_current]
    assert len(current_illusts) == 1
    assert current_illusts[0].version == 2


@pytest.mark.asyncio
async def test_preview_final_tier_params(db_session):
    char = make_character(db_session)
    page = make_page(db_session)
    fake_gen = FakeGen()
    fake_refs = FakeRefsGen()
    fake_storage = FakeStorage()
    budget = illustration.ImageBudget(15)

    await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=True,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    prompt, ref_images, size, quality = fake_refs.calls[-1]
    assert size == illustration.PREVIEW_SIZE
    assert quality == illustration.PREVIEW_QUALITY

    await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=False,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    prompt, ref_images, size, quality = fake_refs.calls[-1]
    assert size == illustration.FINAL_SIZE
    assert quality == illustration.FINAL_QUALITY


@pytest.mark.asyncio
async def test_budget_exceeded_no_gen_call(db_session):
    char = make_character(db_session)
    page = make_page(db_session)
    fake_gen = FakeGen()
    fake_storage = FakeStorage()
    budget = illustration.ImageBudget(2)

    with pytest.raises(illustration.ImageBudgetExceededError):
        await illustration.generate_character_sheet(
            db_session,
            fake_storage,
            char,
            child_id="child-1",
            budget=budget,
            gen=fake_gen
        )

    assert fake_gen.calls == []

    budget2 = illustration.ImageBudget(0)
    with pytest.raises(illustration.ImageBudgetExceededError):
        await illustration.generate_page_illustration(
            db_session,
            fake_storage,
            page,
            [char],
            None,
            child_id="child-1",
            budget=budget2,
            gen=fake_gen
        )

    illusts = db_session.query(Illustration).filter_by(story_page_id=page.id).all()
    assert len(illusts) == 0
    assert len(fake_storage.objects) == 0


def test_budget_spend_and_remaining(db_session):
    budget = illustration.ImageBudget(2)

    assert budget.remaining == 2
    budget.spend(1)
    assert budget.remaining == 1
    budget.spend(1)
    assert budget.remaining == 0

    with pytest.raises(illustration.ImageBudgetExceededError):
        budget.spend(1)


@pytest.mark.asyncio
async def test_page_illustration_uses_existing_sheets_as_refs(db_session):
    char = make_character(db_session)
    page = make_page(db_session)
    fake_storage = FakeStorage()
    fake_gen = FakeGen()
    fake_refs = FakeRefsGen()
    budget = illustration.ImageBudget(15)

    front_key = illustration.sheet_key("child-1", char.id, "front")
    side_key = illustration.sheet_key("child-1", char.id, "side")
    fake_storage.objects[front_key] = b"FRONTBYTES"
    fake_storage.objects[side_key] = b"SIDEBYTES"
    char.ref_image_s3_keys = [side_key, front_key]
    db_session.add(char)
    db_session.flush()

    ill = await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=True,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    assert len(fake_refs.calls) == 1
    assert fake_gen.calls == []

    ref_prompt, ref_images, size, quality = fake_refs.calls[0]
    assert ref_images[0] == b"FRONTBYTES"
    assert b"SIDEBYTES" in ref_images
    assert illustration.REF_CONSISTENCY_INSTRUCTION in ref_prompt
    assert "핑핑" in ref_prompt
    assert ill.gen_params["mode"] == "edits"
    assert set(ill.gen_params["used_refs"]) == {front_key, side_key}
    # 저장 시 WebP로 재인코딩되므로 바이트 동일성 대신 "어떤 생성기가 쓰였는지"를 픽셀 색으로 확인한다.
    stored_webp = Image.open(io.BytesIO(fake_storage.objects[ill.s3_key]))
    assert stored_webp.format == "WEBP"
    expected_pixel = Image.open(io.BytesIO(REFS_PNG)).convert("RGB").getpixel((0, 0))
    stored_pixel = stored_webp.convert("RGB").getpixel((0, 0))
    for stored_ch, expected_ch in zip(stored_pixel, expected_pixel):
        assert abs(stored_ch - expected_ch) <= 8
    assert budget.remaining == 14


@pytest.mark.asyncio
async def test_page_illustration_autogenerates_missing_sheet(db_session):
    char = make_character(db_session)
    page = make_page(db_session)
    fake_storage = FakeStorage()
    fake_gen = FakeGen()
    fake_refs = FakeRefsGen()
    budget = illustration.ImageBudget(15)
    char.ref_image_s3_keys = []
    db_session.add(char)
    db_session.flush()

    ill = await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=True,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    assert len(fake_gen.calls) == 1
    sheet_prompt, s_size, s_quality = fake_gen.calls[0]
    assert "정면" in sheet_prompt
    assert s_size == illustration.PREVIEW_SIZE

    front_key = illustration.sheet_key("child-1", char.id, "front")
    assert char.ref_image_s3_keys == [front_key]
    assert front_key in fake_storage.objects

    assert len(fake_refs.calls) == 1
    assert fake_refs.calls[0][1] == [ONE_PX_PNG]
    assert ill.gen_params["mode"] == "edits"
    assert ill.gen_params["used_refs"] == [front_key]
    assert budget.remaining == 13


@pytest.mark.asyncio
async def test_page_illustration_falls_back_to_text_when_budget_tight(db_session):
    char = make_character(db_session)
    page = make_page(db_session)
    fake_storage = FakeStorage()
    fake_gen = FakeGen()
    fake_refs = FakeRefsGen()
    budget = illustration.ImageBudget(1)
    char.ref_image_s3_keys = []
    db_session.add(char)
    db_session.flush()

    ill = await illustration.generate_page_illustration(
        db_session,
        fake_storage,
        page,
        [char],
        None,
        child_id="child-1",
        budget=budget,
        preview=True,
        gen=fake_gen,
        gen_refs=fake_refs
    )

    assert len(fake_refs.calls) == 0
    assert len(fake_gen.calls) == 1
    assert ill.gen_params["mode"] == "generations"
    assert ill.gen_params["used_refs"] == []
    assert illustration.REF_CONSISTENCY_INSTRUCTION not in ill.gen_params["prompt"]
    assert not char.ref_image_s3_keys
    assert budget.remaining == 0


def make_artwork(db, project_id="proj-1", child_id="child-1", original_bytes=b"CHILDDRAWING", storage=None, understanding=None):
    # Artwork 생성 및 저장소에 원본 등록
    art = Artwork(
        project_id=project_id,
        child_id=child_id,
        s3_key_original="pending",
        content_hash="hash-" + uuid.uuid4().hex,
        understanding=understanding,
    )
    db.add(art)
    db.flush()
    art.s3_key_original = f"originals/{child_id}/{art.id}.png"
    db.flush()
    if storage is not None:
        storage.objects[art.s3_key_original] = original_bytes
    return art


@pytest.mark.asyncio
async def test_enhance_artwork_creates_and_records_key(db_session):
    # enhance_artwork가 보정본 키를 생성하고 understanding에 기록하는지 확인
    storage = FakeStorage()
    fake_refs = FakeRefsGen()
    budget = illustration.ImageBudget(15)
    art = make_artwork(db_session, storage=storage)

    key = await illustration.enhance_artwork(
        db_session, storage, art,
        child_id="child-1",
        budget=budget,
        style_fp={"coloring_style": "crayon"},
        gen_refs=fake_refs,
    )

    assert key == illustration.enhanced_artwork_key("child-1", art.id)
    assert storage.objects[key] == REFS_PNG
    assert art.understanding["enhanced_key"] == key
    assert illustration.get_enhanced_key(art) == key
    assert len(fake_refs.calls) == 1
    prompt, ref_images, size, quality = fake_refs.calls[0]
    assert ref_images == [b"CHILDDRAWING"]
    assert size == illustration.PREVIEW_SIZE and quality == illustration.PREVIEW_QUALITY
    assert illustration.ENHANCE_PROMPT in prompt
    assert "크레용 질감" in prompt
    assert budget.remaining == 14


@pytest.mark.asyncio
async def test_enhance_artwork_is_idempotent(db_session):
    # 같은 artwork를 두 번 보정해도 실제 생성은 한 번만
    storage = FakeStorage()
    fake_refs = FakeRefsGen()
    budget = illustration.ImageBudget(15)
    art = make_artwork(db_session, storage=storage)

    key1 = await illustration.enhance_artwork(
        db_session, storage, art, child_id="child-1", budget=budget, gen_refs=fake_refs
    )
    key2 = await illustration.enhance_artwork(
        db_session, storage, art, child_id="child-1", budget=budget, gen_refs=fake_refs
    )

    assert key1 == key2
    assert len(fake_refs.calls) == 1
    assert budget.remaining == 14


@pytest.mark.asyncio
async def test_enhance_artwork_budget_and_failure(db_session):
    storage = FakeStorage()
    fake_refs = FakeRefsGen()
    art = make_artwork(db_session, storage=storage)

    # 시나리오 1: 예산 부족 → 생성 호출 없음
    budget_empty = illustration.ImageBudget(0)
    with pytest.raises(illustration.ImageBudgetExceededError):
        await illustration.enhance_artwork(
            db_session, storage, art, child_id="child-1", budget=budget_empty, gen_refs=fake_refs
        )
    assert fake_refs.calls == []
    assert illustration.get_enhanced_key(art) is None
    assert not any(k.startswith("derived/") for k in storage.objects)

    # 시나리오 2: 원본 미보유 → EnhanceFailedError(폴백 안내)
    fake_refs2 = FakeRefsGen()
    budget2 = illustration.ImageBudget(5)
    art2 = make_artwork(db_session, storage=None)
    with pytest.raises(illustration.EnhanceFailedError) as excinfo:
        await illustration.enhance_artwork(
            db_session, storage, art2, child_id="child-1", budget=budget2, gen_refs=fake_refs2
        )
    assert "폴백" in str(excinfo.value)


@pytest.mark.asyncio
async def test_generate_sheet_from_artwork_uses_artwork_as_ref(db_session):
    # 파트 1: 원본 그림을 참조로 front 시트 생성
    storage = FakeStorage()
    fake_refs = FakeRefsGen()
    budget = illustration.ImageBudget(15)
    char = make_character(db_session)
    art = make_artwork(db_session, storage=storage)

    keys = await illustration.generate_sheet_from_artwork(
        db_session, storage, char, art, child_id="child-1", budget=budget, gen_refs=fake_refs
    )

    front_key = illustration.sheet_key("child-1", char.id, "front")
    assert len(fake_refs.calls) == 1
    prompt, ref_images, size, quality = fake_refs.calls[0]
    assert ref_images == [b"CHILDDRAWING"]
    assert front_key in keys and front_key in char.ref_image_s3_keys and front_key in storage.objects
    assert "핑핑" in prompt and "흰 배경" in prompt
    assert budget.remaining == 14

    # 파트 2: 보정본이 있으면 보정본 우선, 기존 ref 키는 보존하고 append
    storage2 = FakeStorage()
    fake_refs2 = FakeRefsGen()
    budget2 = illustration.ImageBudget(15)
    char2 = make_character(db_session, name="코코")
    art2 = make_artwork(db_session, storage=storage2)
    enh = illustration.enhanced_artwork_key("child-1", art2.id)
    storage2.objects[enh] = b"ENHANCEDBYTES"
    art2.understanding = {"enhanced_key": enh}
    char2.ref_image_s3_keys = ["existing-key"]
    db_session.flush()

    keys2 = await illustration.generate_sheet_from_artwork(
        db_session, storage2, char2, art2, child_id="child-1", budget=budget2, gen_refs=fake_refs2
    )

    prompt2, ref_images2, _, _ = fake_refs2.calls[0]
    assert ref_images2 == [b"ENHANCEDBYTES"]
    assert keys2 == ["existing-key", illustration.sheet_key("child-1", char2.id, "front")]


@pytest.mark.asyncio
async def test_page_illustration_extra_ref_keys_join_and_cap(db_session):
    EXTRA_KEY = "derived/child-1/artworks/a1/enhanced.png"

    # 시나리오 1: 캐릭터 시트가 3장을 모두 채우면 스타일 참조는 탈락 (상한 유지)
    storage = FakeStorage()
    char = make_character(db_session)
    page = make_page(db_session)

    for view, blob in (("front", b"FRONT"), ("side", b"SIDE"), ("expressions", b"EXPR")):
        k = illustration.sheet_key("child-1", char.id, view)
        storage.objects[k] = blob

    char.ref_image_s3_keys = [
        illustration.sheet_key("child-1", char.id, "front"),
        illustration.sheet_key("child-1", char.id, "side"),
        illustration.sheet_key("child-1", char.id, "expressions"),
    ]
    db_session.add(char)
    db_session.flush()
    storage.objects[EXTRA_KEY] = b"ENHANCED"

    fake_gen = FakeGen()
    fake_refs = FakeRefsGen()
    ill = await illustration.generate_page_illustration(
        db_session, storage, page, [char], None,
        child_id="child-1",
        budget=illustration.ImageBudget(15),
        preview=True,
        extra_ref_keys=[EXTRA_KEY],
        gen=fake_gen,
        gen_refs=fake_refs,
    )

    prompt, ref_images, _, _ = fake_refs.calls[0]
    assert len(ref_images) == illustration.MAX_REF_IMAGES == 3
    assert b"ENHANCED" not in ref_images
    assert ill.gen_params["style_ref"] is False
    assert ill.gen_params["style_ref_keys"] == []

    # 시나리오 2: 남는 슬롯에 스타일 참조 합류
    storage2 = FakeStorage()
    char2 = make_character(db_session, name="코코")
    page2 = make_page(db_session, scene_brief={"description": "코코가 놀아요", "characters": ["코코"]})

    f2 = illustration.sheet_key("child-1", char2.id, "front")
    storage2.objects[f2] = b"FRONT"
    char2.ref_image_s3_keys = [f2]
    db_session.add(char2)
    db_session.flush()
    storage2.objects[EXTRA_KEY] = b"ENHANCED"

    fake_refs2 = FakeRefsGen()
    ill2 = await illustration.generate_page_illustration(
        db_session, storage2, page2, [char2], None,
        child_id="child-1",
        budget=illustration.ImageBudget(15),
        preview=True,
        extra_ref_keys=[EXTRA_KEY],
        gen=FakeGen(),
        gen_refs=fake_refs2,
    )

    prompt2, ref_images2, _, _ = fake_refs2.calls[0]
    assert ref_images2 == [b"FRONT", b"ENHANCED"]
    assert ill2.gen_params["style_ref"] is True
    assert ill2.gen_params["style_ref_keys"] == [EXTRA_KEY]
    assert EXTRA_KEY in ill2.gen_params["used_refs"]

    # 시나리오 3: extra_ref_keys 미지정 시 기존 동작 유지 (하위호환)
    storage3 = FakeStorage()
    char3 = make_character(db_session, name="루루")
    page3 = make_page(db_session, scene_brief={"description": "루루가 놀아요", "characters": ["루루"]})

    f3 = illustration.sheet_key("child-1", char3.id, "front")
    storage3.objects[f3] = b"FRONT3"
    char3.ref_image_s3_keys = [f3]
    db_session.add(char3)
    db_session.flush()

    ill3 = await illustration.generate_page_illustration(
        db_session, storage3, page3, [char3], None,
        child_id="child-1",
        budget=illustration.ImageBudget(15),
        preview=True,
        gen=FakeGen(),
        gen_refs=FakeRefsGen(),
    )

    assert ill3.gen_params["style_ref"] is False and ill3.gen_params["style_ref_keys"] == []


def test_enhance_prompt_and_artwork_modes():
    # ENHANCE_PROMPT 원칙 문구 및 원화 모드 상수 검증
    assert "구도 유지" in illustration.ENHANCE_PROMPT
    assert "사진처럼 사실적인 표현 금지" in illustration.ENHANCE_PROMPT
    assert "no photorealistic" in illustration.ENHANCE_PROMPT
    assert "3D 렌더 금지" in illustration.ENHANCE_PROMPT
    assert "삐뚤삐뚤한 선" in illustration.ENHANCE_PROMPT
    assert illustration.ARTWORK_MODES == {"preserve", "enhance", "both"}
    assert illustration.DEFAULT_ARTWORK_MODE == "both"
    assert illustration.resolve_artwork_mode(None) == "both"
    assert illustration.resolve_artwork_mode("bogus") == "both"
    assert illustration.resolve_artwork_mode("preserve") == "preserve"
    doc = illustration.resolve_artwork_mode.__doc__
    assert "preserve" in doc and "enhance" in doc and "both" in doc


class SeqTransportRecorder:
    """지정한 상태코드 시퀀스를 순서대로 돌려주는 가짜 트랜스포트 + 호출 기록."""

    def __init__(self, statuses, retry_after=None):
        self.statuses = list(statuses)
        self.retry_after = retry_after
        self.calls = 0

    def handler(self, request):
        idx = min(self.calls, len(self.statuses) - 1)
        status = self.statuses[idx]
        self.calls += 1
        headers = {}
        if status == 429 and self.retry_after is not None:
            headers["Retry-After"] = self.retry_after
        if status == 200:
            body = {"data": [{"b64_json": base64.b64encode(b"IMGBYTES").decode("ascii")}]}
            return httpx.Response(200, json=body)
        return httpx.Response(status, json={"error": {"message": "boom"}}, headers=headers)

    def transport(self):
        return httpx.MockTransport(self.handler)


def patch_image_http(monkeypatch, recorder):
    """AsyncClient가 MockTransport를 쓰게 하고, sleep을 즉시 반환시키고, API 키를 주입한다."""
    slept = []

    async def fake_sleep(sec):
        slept.append(sec)

    monkeypatch.setattr(illustration.asyncio, "sleep", fake_sleep)

    real_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = recorder.transport()
        return real_client(*args, **kwargs)

    monkeypatch.setattr(illustration.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(
        illustration,
        "get_settings",
        # 실제 Settings 와 필드를 맞춘다 — illust_backend 가 빠지면 백엔드 분기에서 AttributeError 가 난다
        lambda: types.SimpleNamespace(
            openai_api_key="test-key",
            illust_backend="openai",
            illust_gpu_url="http://127.0.0.1:8189",
            illust_gpu_steps=28,
        ),
    )

    return slept


@pytest.mark.asyncio
async def test_image_retries_on_429_then_succeeds(monkeypatch):
    # 429 → 백오프 대기 후 재시도 성공
    rec = SeqTransportRecorder([429, 200])
    slept = patch_image_http(monkeypatch, rec)
    img = await illustration.generate_image("prompt", size="1024x1024", quality="low")
    assert img == b"IMGBYTES"
    assert rec.calls == 2
    assert len(slept) == 1
    assert 4.0 <= slept[0] <= 6.0


@pytest.mark.asyncio
async def test_image_no_retry_on_400(monkeypatch):
    # 429가 아닌 4xx는 재시도 없이 즉시 실패
    rec = SeqTransportRecorder([400, 200])
    slept = patch_image_http(monkeypatch, rec)
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        await illustration.generate_image("prompt")
    assert excinfo.value.response.status_code == 400
    assert rec.calls == 1
    assert slept == []


@pytest.mark.asyncio
async def test_image_gives_up_after_max_attempts(monkeypatch):
    # 5회 모두 429면 최종 예외
    rec = SeqTransportRecorder([429])
    slept = patch_image_http(monkeypatch, rec)
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        await illustration.generate_image("prompt")
    assert excinfo.value.response.status_code == 429
    assert rec.calls == illustration.MAX_IMAGE_ATTEMPTS == 5
    assert len(slept) == 4
    assert slept[0] < slept[1] < slept[2] <= slept[3] * 1.5


@pytest.mark.asyncio
async def test_image_respects_retry_after_header(monkeypatch):
    # Retry-After 헤더를 지터 없이 그대로 존중
    rec = SeqTransportRecorder([429, 200], retry_after="7")
    slept = patch_image_http(monkeypatch, rec)
    img = await illustration.generate_image("prompt")
    assert img == b"IMGBYTES"
    assert slept == [7.0]


@pytest.mark.asyncio
async def test_image_retries_on_5xx_and_refs_path_shares_logic(monkeypatch):
    # 5xx도 재시도하며, edits(참조 이미지) 경로도 같은 공통 로직을 공유
    rec = SeqTransportRecorder([503, 500, 200])
    slept = patch_image_http(monkeypatch, rec)
    img = await illustration.generate_image_with_refs(
        "prompt", [b"REFPNG"], size="1024x1024", quality="low"
    )
    assert img == b"IMGBYTES"
    assert rec.calls == 3
    assert len(slept) == 2
    assert illustration.IMAGE_CONCURRENCY == 4  # 삽화 병렬화 동시성 레벨
