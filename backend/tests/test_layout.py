import io
import os
import types
import pytest
from PIL import Image
from app.engines import layout


def make_png(width, height, color=(90, 140, 200)) -> bytes:
    """Create a PNG image and return as bytes."""
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FakeStorage:
    def __init__(self):
        self.objects = {}

    def put_derived(self, key, data, content_type):
        self.objects[key] = data
        return key


def test_compose_page_templates_valid_webp():
    """Test that compose_page produces valid WebP for all templates."""
    img = make_png(1024, 1024)

    for template in ["image_top", "image_full", "artwork_feature"]:
        out = layout.compose_page(img, "핑핑이 숲속에서 뛰어놀아요.", template, "B")
        result = Image.open(io.BytesIO(out))
        assert result.format == "WEBP"
        assert result.size == layout.PAGE_SIZE


def test_compose_page_unknown_template():
    """Test that unknown template raises ValueError."""
    with pytest.raises(ValueError):
        layout.compose_page(make_png(64, 64), "x", "nope", "B")


def test_wrap_text_and_font_shrink():
    """Test text wrapping and font size fitting."""
    font = layout.load_font(80)
    long_text = ("아주 " * 60).strip()

    lines = layout.wrap_text(long_text, font, 500)
    assert len(lines) > 1
    assert all(font.getlength(l) <= 500 for l in lines)

    pt, lines2, _ = layout.fit_text(long_text, "B", 800, 400)
    assert pt < layout.FONT_BY_AGE["B"]["pt"]
    assert pt >= layout.MIN_FONT_PT

    pt3, _, _ = layout.fit_text("안녕", "B", 1800, 1200)
    assert pt3 == layout.FONT_BY_AGE["B"]["pt"]


def test_compose_artwork_page_preserves_aspect_ratio():
    """Test that artwork page preserves aspect ratio."""
    art = make_png(300, 600, (255, 0, 0))
    out = layout.compose_artwork_page(art, "다은이가 그린 그림이에요", "A")
    result = Image.open(io.BytesIO(out)).convert("RGB")

    corner_pixel = result.getpixel((5, 5))
    assert all(c > 240 for c in corner_pixel)

    r, g, b = result.split()
    red_mask = r.point(lambda v: 255 if v > 200 else 0)
    non_red = g.point(lambda v: 255 if v < 60 else 0)

    from PIL import ImageChops
    combined = ImageChops.multiply(red_mask, non_red)
    bbox = combined.getbbox()

    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    assert h > w
    assert abs((w / h) - 0.5) < 0.1


@pytest.mark.skipif(
    not any(os.path.exists(p) for p in layout.FONT_CANDIDATES),
    reason="한글 폰트 후보(FONT_CANDIDATES)가 맥 경로뿐이라 리눅스 러너에선 제목이 그려지지 않는다",
)
def test_compose_cover_renders_title():
    """Test that cover composition renders title and author."""
    bg = make_png(512, 512, (40, 80, 60))

    with_title = layout.compose_cover(bg, "핑핑의 모험", "다은", "B")
    without_title = layout.compose_cover(bg, "", "다은", "B")

    result1 = Image.open(io.BytesIO(with_title))
    result2 = Image.open(io.BytesIO(without_title))

    assert result1.format == "WEBP"
    assert result1.size == layout.PAGE_SIZE
    assert result2.format == "WEBP"
    assert result2.size == layout.PAGE_SIZE
    assert with_title != without_title

    with_author1 = layout.compose_cover(bg, "t", "가나다", "B")
    with_author2 = layout.compose_cover(bg, "t", "라마바", "B")
    assert with_author1 != with_author2


@pytest.mark.asyncio
async def test_layout_book_keys_order_and_count():
    """Test that layout_book produces correct keys and ordering."""
    story = types.SimpleNamespace(id="story-1")

    pages = [
        (types.SimpleNamespace(page_no=0, text="표지"), make_png(256, 256)),
        (types.SimpleNamespace(page_no=1, text="본문 1"), make_png(256, 256)),
        (types.SimpleNamespace(page_no=2, text="본문 2"), make_png(256, 256)),
        (types.SimpleNamespace(page_no=3, text="본문 3"), make_png(256, 256)),
    ]

    pages_shuffled = [pages[3], pages[0], pages[1], pages[2]]

    storage = FakeStorage()
    result = await layout.layout_book(
        None,
        storage,
        story=story,
        pages_with_images=pages_shuffled,
        artwork_bytes=make_png(300, 400, (200, 50, 50)),
        artwork_caption="다은이가 그린 그림이에요",
        title="핑핑의 모험",
        author_line="다은",
        child_id="child-1",
        age_stage="B",
        template="image_top",
    )

    base = "derived/child-1/book/story-1"
    assert result["cover_key"] == f"{base}/cover.webp"
    assert result["cover_thumb_key"] == f"{base}/cover_thumb.webp"
    assert result["page_keys"] == [f"{base}/page_{n}.webp" for n in (1, 2, 3, 4)]
    assert result["page_count"] == 4
    # 표지 썸네일이 추가로 저장된다 (목록 화면용)
    assert set(storage.objects) == {result["cover_key"], result["cover_thumb_key"], *result["page_keys"]}

    for key in [result["cover_key"]] + result["page_keys"]:
        img = Image.open(io.BytesIO(storage.objects[key]))
        assert img.size == layout.PAGE_SIZE


def test_font_by_age_stage_sizes():
    """Test that font sizes and line heights are properly ordered by age stage."""
    assert layout.FONT_BY_AGE["A"]["pt"] > layout.FONT_BY_AGE["B"]["pt"]
    assert layout.FONT_BY_AGE["B"]["pt"] > layout.FONT_BY_AGE["C"]["pt"]

    assert layout.FONT_BY_AGE["A"]["line_height"] >= layout.FONT_BY_AGE["B"]["line_height"]
    assert layout.FONT_BY_AGE["B"]["line_height"] >= layout.FONT_BY_AGE["C"]["line_height"]

    pt_a = layout.fit_text("안녕", "A", 1800, 1200)[0]
    pt_b = layout.fit_text("안녕", "B", 1800, 1200)[0]
    assert pt_a > pt_b
