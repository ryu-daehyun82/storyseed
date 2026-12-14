"""이미지 전송 최적화 헬퍼 (WebP 변환 · 썸네일 생성).

PNG 무손실은 그림책 삽화(부드러운 그라데이션)에 최악의 선택이라 전송량이 1~4MB에 달했다.
WebP q90으로 저장하면 해상도를 유지한 채 90~97% 줄어든다(실측 PSNR 41~46dB, 육안 무열화).
"""

from io import BytesIO

from PIL import Image

WEBP_QUALITY = 90  # 사용자에게 직접 서빙되는 원본 크기 이미지 품질
WEBP_METHOD = 6  # 인코딩 탐색 강도(느리지만 최소 용량). 생성 파이프라인은 이미 초 단위라 무시 가능
THUMB_MAX_EDGE = 384  # 목록 카드 폭(모바일 2열 ≈176 CSS px) × DPR2 = 352px를 덮는 최소 값
THUMB_QUALITY = 75
WEBP_CONTENT_TYPE = "image/webp"
WEBP_EXT = "webp"


def to_webp_bytes(source: bytes | Image.Image, quality: int = WEBP_QUALITY) -> bytes:
    """이미지 바이트 또는 PIL Image 객체를 WebP 바이트로 변환한다.

    Args:
        source: 원본 이미지 바이트 또는 이미 열린 PIL Image 객체.
        quality: WebP 인코딩 품질 (0~100).

    Returns:
        WebP 형식의 이미지 바이트.

    Raises:
        ValueError: 이미지를 열 수 없는 경우.
    """
    try:
        if isinstance(source, bytes):
            img = Image.open(BytesIO(source))
        else:
            img = source
    except Exception as exc:
        raise ValueError("이미지를 열 수 없습니다.") from exc

    # 투명 채널 유지 여부 판단
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        if img.mode != "RGBA":
            img = img.convert("RGBA")
    else:
        img = img.convert("RGB")

    buf = BytesIO()
    img.save(buf, format="WEBP", quality=quality, method=WEBP_METHOD)
    return buf.getvalue()


def make_thumb_bytes(
    source: bytes | Image.Image,
    max_edge: int = THUMB_MAX_EDGE,
    quality: int = THUMB_QUALITY,
) -> bytes:
    """이미지의 썸네일을 WebP 바이트로 생성한다.

    Args:
        source: 원본 이미지 바이트 또는 이미 열린 PIL Image 객체.
        max_edge: 썸네일 최대 변 길이 (px). 비율을 유지하며 이 값을 넘지 않는다.
        quality: WebP 인코딩 품질 (0~100).

    Returns:
        WebP 형식의 썸네일 이미지 바이트.

    Raises:
        ValueError: 이미지를 열 수 없는 경우.
    """
    try:
        if isinstance(source, bytes):
            img = Image.open(BytesIO(source))
        else:
            img = source.copy()
    except Exception as exc:
        raise ValueError("이미지를 열 수 없습니다.") from exc

    img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    return to_webp_bytes(img, quality=quality)


def swap_ext(key: str, ext: str = WEBP_EXT) -> str:
    """파일 확장자를 지정된 확장자로 교체한다.

    Args:
        key: 파일 경로 (예: "a/b/v1.png").
        ext: 교체할 확장자 (기본값: "webp").

    Returns:
        확장자가 교체된 경로 (예: "a/b/v1.webp").
    """
    directory, _, filename = key.rpartition("/")
    if "." in filename:
        base, _, _ = filename.rpartition(".")
        new_filename = f"{base}.{ext}"
    else:
        new_filename = f"{filename}.{ext}"

    if directory:
        return f"{directory}/{new_filename}"
    return new_filename


def thumb_key_for(key: str) -> str:
    """썸네일용 형제 키를 생성한다.

    Args:
        key: 원본 이미지 경로 (예: "a/b/v1.webp").

    Returns:
        썸네일 경로 (예: "a/b/v1_thumb.webp").
    """
    directory, _, filename = key.rpartition("/")
    if "." in filename:
        base, _, _ = filename.rpartition(".")
        thumb_filename = f"{base}_thumb.webp"
    else:
        thumb_filename = f"{filename}_thumb.webp"

    if directory:
        return f"{directory}/{thumb_filename}"
    return thumb_filename
