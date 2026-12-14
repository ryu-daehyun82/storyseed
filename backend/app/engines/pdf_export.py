"""PDF Export Engine — 정본 설계서 §8 PDF 시퀀스 (MVP: screen profile 150dpi; 300dpi 인쇄판은 Beta에서 추가 예정)."""

import io
from datetime import datetime, timedelta, timezone
from typing import List

from PIL import Image, ImageDraw, ImageFont

from app.models import Story, BookExport

WATERMARK_TEXT = "StorySeed 미리보기"


def add_watermark(img: Image.Image, text: str = WATERMARK_TEXT) -> Image.Image:
    """Draw a semi-transparent watermark on the bottom-right corner of the image."""
    img = img.convert("RGB")
    overlay = Image.new("RGBA", img.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)

    # Try common macOS Korean fonts
    font_size = max(18, img.width // 40)
    font = None
    for font_path in [
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    ]:
        try:
            font = ImageFont.truetype(font_path, font_size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()

    # Measure text to position in bottom-right corner with 20px margin
    bbox = draw.textbbox((0, 0), text, font=font)
    text_width = bbox[2] - bbox[0]
    text_height = bbox[3] - bbox[1]

    margin = 20
    x = img.width - text_width - margin
    y = img.height - text_height - margin

    # Semi-transparent text (alpha 90)
    draw.text((x, y), text, font=font, fill=(128, 128, 128, 90))

    # Composite overlay onto original image and convert back to RGB
    result = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    return result


async def build_pdf(storage, page_keys: List[str], *, watermark: bool = True) -> bytes:
    """Convert a list of page image keys into a single PDF bytes."""
    if not page_keys:
        raise ValueError("page_keys cannot be empty")

    buf = io.BytesIO()
    images = []

    for key in page_keys:
        data = storage.get_bytes(key)
        img = Image.open(io.BytesIO(data)).convert("RGB")
        if watermark:
            img = add_watermark(img)
        images.append(img)

    # Save first image with append_images for the rest
    images[0].save(
        buf,
        format="PDF",
        save_all=True,
        append_images=images[1:],
        resolution=150,
    )

    return buf.getvalue()


async def export_book_pdf(db, storage, book, *, child_id) -> BookExport:
    """Create or return an existing PDF export for the given book."""
    # Reuse existing completed export if available
    existing = (
        db.query(BookExport)
        .filter(
            BookExport.book_id == book.id,
            BookExport.format == "pdf",
            BookExport.profile == "screen",
            BookExport.status == "done",
        )
        .first()
    )
    if existing:
        return existing

    # Get the associated story
    story = (
        db.query(Story)
        .filter(Story.project_id == book.project_id)
        .first()
    )
    if not story:
        raise ValueError("story not found for book")

    # 표지와 본문 페이지는 같은 레이아웃 실행에서 같은 포맷으로 저장되므로
    # 표지 키의 확장자가 곧 본문 페이지의 확장자다.
    # 하드코딩된 .png는 신규 WebP 책의 PDF 내보내기를 깨뜨린다.
    cover_basename = book.cover_s3_key.rsplit("/", 1)[-1]
    page_ext = cover_basename.rsplit(".", 1)[-1].lower() if "." in cover_basename else "png"

    # Build page keys: cover first, then pages
    page_keys = [book.cover_s3_key] + [
        f"derived/{child_id}/book/{story.id}/page_{n}.{page_ext}"
        for n in range(1, book.page_count + 1)
    ]

    pdf_bytes = await build_pdf(storage, page_keys, watermark=True)
    key = f"derived/{child_id}/exports/{book.id}.pdf"
    storage.put_derived(key, pdf_bytes, "application/pdf")

    export = BookExport(
        book_id=book.id,
        format="pdf",
        profile="screen",
        s3_key=key,
        status="done",
        file_size_bytes=len(pdf_bytes),
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db.add(export)
    db.commit()
    db.refresh(export)
    return export
