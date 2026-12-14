"""Layout Engine — 정본 설계서 §11 기반 조판 엔진 (Pillow 합성, 외부 API 없음)."""

import io
from typing import Optional
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.core.imaging import WEBP_CONTENT_TYPE, make_thumb_bytes, thumb_key_for, to_webp_bytes
from app.core.logging import get_logger

logger = get_logger(__name__)

PAGE_SIZE = (2048, 2048)  # 정본 §11.5 디지털 전용 2048x2048px 기준, 정사각 판형 210x210mm 정합
PX_PER_MM = PAGE_SIZE[0] / 210
PT_TO_PX = PX_PER_MM * 0.352778  # 1pt = 0.352778mm
MARGIN = int(12 * PX_PER_MM)  # 정본: 안전 영역 텍스트 마진 12mm
MIN_FONT_PT = 12
FONT_BY_AGE = {
    "A": {"pt": 28, "line_height": 1.8},
    "B": {"pt": 22, "line_height": 1.6},
    "C": {"pt": 16, "line_height": 1.5}
}
FONT_CANDIDATES = [
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    "/Library/Fonts/AppleSDGothicNeo.ttc"
]
LAYOUT_TEMPLATES = {
    "image_top": "img_top_text_bottom",
    "image_full": "img_full_bleed_text_overlay",
    "artwork_feature": "original_artwork_page"
}
TEXT_COLOR = (34, 34, 34)


def load_font(size_px: int) -> ImageFont.FreeTypeFont:
    """Load font from candidates with fallback to default."""
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size_px)
        except (OSError, IOError):
            continue
    try:
        return ImageFont.load_default(size=size_px)
    except TypeError:
        return ImageFont.load_default()


def wrap_text(text: str, font, max_width: int) -> list[str]:
    """Korean char-unit line wrapping within max_width."""
    if not text:
        return [""]
    wrapped_lines = []
    for segment in text.split("\n"):
        if segment == "":
            wrapped_lines.append("")
            continue
        current_line = ""
        for char in segment:
            candidate = current_line + char
            char_width = font.getlength(candidate)
            if char_width > max_width and current_line:
                wrapped_lines.append(current_line.strip())
                current_line = char.lstrip()
            else:
                current_line = candidate
        if current_line:
            wrapped_lines.append(current_line.strip())
    return wrapped_lines if wrapped_lines else [""]


def fit_text(text: str, age_stage: str, max_width: int, max_height: int, start_pt: Optional[int] = None) -> tuple[int, list[str], ImageFont.FreeTypeFont]:
    """Fit text within bounds by reducing font size."""
    stage_info = FONT_BY_AGE.get(age_stage, FONT_BY_AGE["B"])
    pt = start_pt if start_pt is not None else stage_info["pt"]
    line_height = stage_info["line_height"]
    while True:
        size_px = round(pt * PT_TO_PX)
        font = load_font(size_px)
        lines = wrap_text(text, font, max_width)
        total_height = len(lines) * size_px * line_height
        if total_height <= max_height or pt <= MIN_FONT_PT:
            return (pt, lines, font)
        pt -= 2
        if pt < MIN_FONT_PT:
            pt = MIN_FONT_PT


def _draw_text_block(img: Image.Image, text: str, box: tuple[int, int, int, int], age_stage: str, fill=TEXT_COLOR, start_pt: Optional[int] = None) -> None:
    """Draw text horizontally and vertically centered in box."""
    x0, y0, x1, y1 = box
    box_width = x1 - x0
    box_height = y1 - y0
    pt, lines, font = fit_text(text, age_stage, box_width, box_height, start_pt=start_pt)
    stage_info = FONT_BY_AGE.get(age_stage, FONT_BY_AGE["B"])
    line_height = stage_info["line_height"]
    line_advance = int(pt * PT_TO_PX * line_height)
    total_text_height = len(lines) * line_advance
    y_start = y0 + (box_height - total_text_height) // 2
    draw = ImageDraw.Draw(img)
    y = y_start
    for line in lines:
        line_width = font.getlength(line)
        x = x0 + (box_width - line_width) // 2
        draw.text((x, y), line, font=font, fill=fill)
        y += line_advance


def _load_image(data: bytes) -> Image.Image:
    """Load image from bytes and convert to RGB."""
    return Image.open(io.BytesIO(data)).convert("RGB")


def _to_webp_bytes(img: Image.Image) -> bytes:
    """WebP q90으로 저장한다.

    PNG 무손실은 그라데이션이 많은 삽화에 최악이라 2048×2048 한 장이 1.2~3.8MB였다.
    WebP q90은 해상도 그대로 85~95% 줄어들고 육안 열화가 없다(실측 PSNR 43~46dB).
    """
    return to_webp_bytes(img)


def compose_page(illustration_bytes: bytes, text: str, template: str = "image_top", age_stage: str = "B") -> bytes:
    """Compose a single book page based on template."""
    if template not in LAYOUT_TEMPLATES:
        raise ValueError(f"unknown template: {template}")
    if template == "artwork_feature":
        return _compose_framed(illustration_bytes, text, age_stage)
    img = _load_image(illustration_bytes)
    if template == "image_top":
        canvas = Image.new("RGB", PAGE_SIZE, "white")
        img_fit = ImageOps.fit(img, (PAGE_SIZE[0], PAGE_SIZE[1] * 2 // 3))
        canvas.paste(img_fit, (0, 0))
        text_box = (MARGIN, PAGE_SIZE[1] * 2 // 3 + MARGIN, PAGE_SIZE[0] - MARGIN, PAGE_SIZE[1] - MARGIN)
        _draw_text_block(canvas, text, text_box, age_stage)
        return _to_webp_bytes(canvas)
    elif template == "image_full":
        img_fit = ImageOps.fit(img, PAGE_SIZE)
        canvas = Image.new("RGB", PAGE_SIZE)
        canvas.paste(img_fit, (0, 0))
        overlay = Image.new("RGBA", PAGE_SIZE, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        band_y = PAGE_SIZE[1] * 2 // 3
        draw.rectangle([(0, band_y), (PAGE_SIZE[0], PAGE_SIZE[1])], fill=(255, 255, 255, 215))
        canvas = canvas.convert("RGBA")
        canvas = Image.alpha_composite(canvas, overlay)
        canvas = canvas.convert("RGB")
        text_box = (MARGIN, band_y + MARGIN, PAGE_SIZE[0] - MARGIN, PAGE_SIZE[1] - MARGIN)
        _draw_text_block(canvas, text, text_box, age_stage)
        return _to_webp_bytes(canvas)


def _compose_framed(artwork_bytes: bytes, caption: str, age_stage: str) -> bytes:
    """원화 보존 모드: 여백 액자형 레이아웃."""
    canvas = Image.new("RGB", PAGE_SIZE, "white")
    caption_band_height = PAGE_SIZE[1] // 6
    caption_box = (MARGIN, PAGE_SIZE[1] - caption_band_height + MARGIN, PAGE_SIZE[0] - MARGIN, PAGE_SIZE[1] - MARGIN)
    inner_x0 = 2 * MARGIN
    inner_y0 = 2 * MARGIN
    inner_x1 = PAGE_SIZE[0] - 2 * MARGIN
    inner_y1 = PAGE_SIZE[1] - caption_band_height - MARGIN
    inner_width = inner_x1 - inner_x0
    inner_height = inner_y1 - inner_y0
    artwork = _load_image(artwork_bytes)
    artwork.thumbnail((inner_width, inner_height), Image.Resampling.LANCZOS)
    paste_x = inner_x0 + (inner_width - artwork.width) // 2
    paste_y = inner_y0 + (inner_height - artwork.height) // 2
    canvas.paste(artwork, (paste_x, paste_y))
    draw = ImageDraw.Draw(canvas)
    padding = 5
    draw.rectangle([(paste_x - padding, paste_y - padding), (paste_x + artwork.width + padding, paste_y + artwork.height + padding)], outline=(200, 200, 200), width=4)
    _draw_text_block(canvas, caption, caption_box, age_stage)
    return _to_webp_bytes(canvas)


def compose_artwork_page(artwork_bytes: bytes, caption: str, age_stage: str = "B") -> bytes:
    """원화 보존 모드 1 — 원본 무보정 삽입(비율 유지 리사이즈만), 캡션 예: "○○가 그린 그림이에요"."""
    return _compose_framed(artwork_bytes, caption, age_stage)


def compose_cover(illustration_bytes: bytes, title: str, author_line: str, age_stage: str = "B") -> bytes:
    """표지 합성: 배경 이미지 + 반투명 밴드에 제목과 저자 정보."""
    img = _load_image(illustration_bytes)
    img_fit = ImageOps.fit(img, PAGE_SIZE)
    canvas = img_fit.convert("RGBA")
    overlay = Image.new("RGBA", PAGE_SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    title_band_y1 = MARGIN + PAGE_SIZE[1] // 5
    draw.rectangle([(0, MARGIN), (PAGE_SIZE[0], title_band_y1)], fill=(255, 255, 255, 215))
    author_band_y0 = PAGE_SIZE[1] - MARGIN - PAGE_SIZE[1] // 10
    draw.rectangle([(0, author_band_y0), (PAGE_SIZE[0], PAGE_SIZE[1] - MARGIN)], fill=(255, 255, 255, 215))
    canvas = Image.alpha_composite(canvas, overlay)
    canvas = canvas.convert("RGB")
    stage_info = FONT_BY_AGE.get(age_stage, FONT_BY_AGE["B"])
    start_pt = stage_info["pt"] * 2
    title_box = (MARGIN, MARGIN, PAGE_SIZE[0] - MARGIN, title_band_y1)
    _draw_text_block(canvas, title, title_box, age_stage, start_pt=start_pt)
    author_box = (MARGIN, author_band_y0, PAGE_SIZE[0] - MARGIN, PAGE_SIZE[1] - MARGIN)
    _draw_text_block(canvas, f"글·그림: {author_line}", author_box, age_stage)
    return _to_webp_bytes(canvas)


async def layout_book(db, storage, *, story, pages_with_images, artwork_bytes, artwork_caption, artworks=None, title, author_line, child_id, age_stage, template="image_top") -> dict:
    """표지 + 본문 페이지 + 원화 페이지를 합성해 storage에 저장.

    artworks가 없으면 레거시 동작: artwork_bytes 한 장을 본문 앞에 액자 페이지로 배치.
    artworks가 주어지면: 각 원화를 그 원화의 대표 객체(labels)가 본문에 처음 등장하는
    페이지 바로 뒤에 삽입하고, 매칭되지 않은 원화는 마지막 "내가 그린 그림들" 갤러리로 모은다.
    """
    base = f"derived/{child_id}/book/{story.id}"
    cover_bytes = None
    if pages_with_images:
        for page, img_bytes in pages_with_images:
            if page.page_no == 0:
                cover_bytes = img_bytes
                break
        if cover_bytes is None:
            cover_bytes = pages_with_images[0][1]
    if cover_bytes is None:
        raise ValueError("No image data available for cover")
    cover_img = compose_cover(cover_bytes, title, author_line, age_stage)
    cover_key = f"{base}/cover.webp"
    storage.put_derived(cover_key, cover_img, WEBP_CONTENT_TYPE)

    # 책장·승인 목록은 표지를 그리드로 깔기 때문에 원본(2.7MB)을 그대로 주면 목록만 수십 MB다.
    # 썸네일 생성이 실패해도 책 생성 전체를 실패시키지 않는다(프런트가 원본으로 폴백).
    cover_thumb_key = None
    try:
        cover_thumb_key = thumb_key_for(cover_key)
        storage.put_derived(cover_thumb_key, make_thumb_bytes(cover_img), WEBP_CONTENT_TYPE)
    except Exception:
        cover_thumb_key = None
        logger.warning("표지 썸네일 생성 실패 — 원본으로 폴백 (key=%s)", cover_key)

    page_keys = []
    page_num = 1

    # 레거시 경로: artworks가 없으면 기존 단일 원화 동작 그대로
    if not artworks:
        if artwork_bytes is not None:
            artwork_img = compose_artwork_page(artwork_bytes, artwork_caption or "", age_stage)
            artwork_key = f"{base}/page_{page_num}.webp"
            storage.put_derived(artwork_key, artwork_img, WEBP_CONTENT_TYPE)
            page_keys.append(artwork_key)
            page_num += 1
        body_pages = [(p, img) for p, img in pages_with_images if p.page_no > 0]
        body_pages.sort(key=lambda x: x[0].page_no)
        for page, img_bytes in body_pages:
            page_img = compose_page(img_bytes, page.text, template, age_stage)
            page_key = f"{base}/page_{page_num}.webp"
            storage.put_derived(page_key, page_img, WEBP_CONTENT_TYPE)
            page_keys.append(page_key)
            page_num += 1
        return {
            "cover_key": cover_key,
            "cover_thumb_key": cover_thumb_key,
            "page_keys": page_keys,
            "page_count": len(page_keys),
            "artwork_page_count": 1 if artwork_bytes is not None else 0,
            "gallery_page_count": 0,
        }

    # 신규 경로: 원화 N장을 본문에 매칭 삽입
    body_pages = [(p, img) for p, img in pages_with_images if p.page_no > 0]
    body_pages.sort(key=lambda x: x[0].page_no)

    # 각 원화의 대표 객체가 처음 등장하는 본문 페이지를 찾는다 (한 페이지에 한 원화만)
    claimed_page_nos = set()
    artwork_anchors = {}
    for art_idx, art in enumerate(artworks):
        labels = art.get("labels") or []
        anchor_page_no = None
        if labels:
            for page, _ in body_pages:
                if page.page_no not in claimed_page_nos and any(label in (page.text or "") for label in labels):
                    anchor_page_no = page.page_no
                    claimed_page_nos.add(page.page_no)
                    break
        artwork_anchors[art_idx] = anchor_page_no

    # 본문 페이지 순서대로 렌더링하고, 매칭된 원화를 바로 뒤에 끼워 넣는다
    inline_artwork_count = 0
    for page, img_bytes in body_pages:
        page_img = compose_page(img_bytes, page.text, template, age_stage)
        page_key = f"{base}/page_{page_num}.webp"
        storage.put_derived(page_key, page_img, WEBP_CONTENT_TYPE)
        page_keys.append(page_key)
        page_num += 1

        for art_idx, anchor_page_no in artwork_anchors.items():
            if anchor_page_no == page.page_no:
                art = artworks[art_idx]
                artwork_img = compose_artwork_page(art["bytes"], art.get("caption") or "", age_stage)
                artwork_key = f"{base}/page_{page_num}.webp"
                storage.put_derived(artwork_key, artwork_img, WEBP_CONTENT_TYPE)
                page_keys.append(artwork_key)
                page_num += 1
                inline_artwork_count += 1

    # 매칭 실패한 원화는 책 마지막 갤러리 섹션으로
    gallery_page_count = 0
    for art_idx, anchor_page_no in artwork_anchors.items():
        if anchor_page_no is None:
            art = artworks[art_idx]
            gallery_caption = art.get("caption") or "내가 그린 그림들"
            artwork_img = compose_artwork_page(art["bytes"], gallery_caption, age_stage)
            artwork_key = f"{base}/page_{page_num}.webp"
            storage.put_derived(artwork_key, artwork_img, WEBP_CONTENT_TYPE)
            page_keys.append(artwork_key)
            page_num += 1
            gallery_page_count += 1

    return {
        "cover_key": cover_key,
        "cover_thumb_key": cover_thumb_key,
        "page_keys": page_keys,
        "page_count": len(page_keys),
        "artwork_page_count": inline_artwork_count + gallery_page_count,
        "gallery_page_count": gallery_page_count,
    }
