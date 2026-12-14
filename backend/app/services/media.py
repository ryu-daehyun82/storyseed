import hashlib
import re
import struct
from io import BytesIO

from PIL import Image, ImageOps

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_AUDIO_SECONDS = 180
MAX_TEXT_BYTES = 1 * 1024 * 1024  # 텍스트 파일 첨부 상한 1MB; 5만 자 한글은 약 150KB이므로 문자 수 상한이 먼저 걸린다
MAX_TEXT_CHARS = 50000  # 이야기 텍스트 상한; 긴 메모·일기 지원, 파이프라인에서 압축
ALLOWED_AUDIO_EXTS = {"mp3", "m4a", "wav", "webm", "mp4", "mpga", "mpeg"}  # Whisper API가 받는 형식
UNSUPPORTED_AUDIO_EXTS = {"aac", "ogg"}  # 업로드는 인식하되 전사 불가 → 415로 안내
ALLOWED_TEXT_EXTS = {"txt", "md"}
# 근사값(정확도 목적 아님)
ASSUMED_BITRATE_BPS: dict[str, int] = {
    "webm": 48000,
    "ogg": 48000,
    "m4a": 128000,
    "mp4": 128000,
    "aac": 128000,
    "mp3": 128000,
    "mpga": 128000,
    "mpeg": 128000,
    "wav": 1411000,
}
DURATION_ESTIMATE_TOLERANCE = 1.5  # 추정치는 오차가 크므로 상한 판정에 여유를 둔다


class InvalidImageError(Exception):
    """Raised when image processing fails."""
    pass


def sha256_hex(data: bytes) -> str:
    """Compute SHA256 hexdigest of data."""
    return hashlib.sha256(data).hexdigest()


def strip_exif_and_normalize(data: bytes) -> tuple[bytes, int, int]:
    """Strip EXIF and normalize image to PNG.

    Returns:
        Tuple of (png_bytes, width, height)

    Raises:
        InvalidImageError: If image cannot be opened or processed.
    """
    try:
        img = Image.open(BytesIO(data))
        img.verify()
    except Exception as e:
        raise InvalidImageError(f"failed to open image: {e}") from e

    try:
        img = Image.open(BytesIO(data))
        transposed = ImageOps.exif_transpose(img)
        img = transposed if transposed is not None else img

        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")

        clean = Image.new(img.mode, img.size)
        clean.putdata(list(img.getdata()))

        png_buffer = BytesIO()
        clean.save(png_buffer, format="PNG")
        png_bytes = png_buffer.getvalue()

        return png_bytes, clean.width, clean.height
    except InvalidImageError:
        raise
    except Exception as e:
        raise InvalidImageError(f"failed to process image: {e}") from e


def estimate_audio_duration(data: bytes, ext: str) -> int | None:
    """외부 의존성 없이 오디오 길이를 근사한다.

    정확도가 아니라 (1) 180초 초과 차단 (2) UI 표시가 목적이다. 실패하면 None.
    """
    try:
        ext = ext.lower().lstrip(".")

        if ext == "wav":
            duration = _wav_duration(data)
            if duration is not None:
                return max(0, int(round(duration)))
        elif ext in ("mp3", "mpga", "mpeg"):
            duration = _mp3_duration(data)
            if duration is not None:
                return max(0, int(round(duration)))

        # 파일 크기 기반 근사(가정 비트레이트) — 정확도가 아니라 근사가 목적
        bitrate = ASSUMED_BITRATE_BPS.get(ext)
        if not bitrate:
            return None

        seconds = len(data) * 8 / bitrate
        return max(0, int(round(seconds)))
    except Exception:
        return None


def _wav_duration(data: bytes) -> float | None:
    """RIFF/WAVE 헤더를 파싱해 길이(초)를 구한다. 실패하면 None."""
    try:
        if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
            return None

        fmt_byte_rate = None
        data_size = None
        offset = 12
        max_iterations = 100
        iterations = 0

        while offset + 8 <= len(data) and iterations < max_iterations:
            iterations += 1
            chunk_id = data[offset:offset + 4]
            chunk_size = struct.unpack("<I", data[offset + 4:offset + 8])[0]
            chunk_body_start = offset + 8
            chunk_body_end = chunk_body_start + chunk_size

            if chunk_id == b"fmt " and chunk_size >= 16:
                fmt_byte_rate = struct.unpack(
                    "<I", data[chunk_body_start + 8:chunk_body_start + 12]
                )[0]
            elif chunk_id == b"data":
                if chunk_size == 0 or chunk_body_end > len(data):
                    data_size = len(data) - chunk_body_start
                else:
                    data_size = chunk_size

            # 청크는 워드 정렬 — 홀수 크기면 패딩 1바이트가 붙는다
            padded_size = chunk_size + (chunk_size % 2)
            offset = chunk_body_start + padded_size

        if fmt_byte_rate is None or data_size is None or fmt_byte_rate == 0:
            return None

        return data_size / fmt_byte_rate
    except Exception:
        return None


def _mp3_duration(data: bytes) -> float | None:
    """CBR 가정 근사 — ID3v2 태그를 건너뛰고 첫 프레임 헤더의 비트레이트를 쓴다."""
    MPEG1_L3_BITRATES = [None, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, None]
    MPEG2_L3_BITRATES = [None, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, None]

    try:
        audio_start = 0

        # ID3v2 태그 건너뛰기(synchsafe 크기 — 각 바이트 하위 7비트)
        if len(data) >= 10 and data[0:3] == b"ID3":
            size = (
                ((data[6] & 0x7F) << 21)
                | ((data[7] & 0x7F) << 14)
                | ((data[8] & 0x7F) << 7)
                | (data[9] & 0x7F)
            )
            audio_start = 10 + size

        # 앞쪽 8KB 안에서 프레임 싱크를 찾는다
        search_limit = min(audio_start + 8192, len(data))
        for i in range(audio_start, max(audio_start, search_limit - 1)):
            if data[i] == 0xFF and (data[i + 1] & 0xE0) == 0xE0:
                if i + 4 > len(data):
                    return None

                b1 = data[i + 1]
                b2 = data[i + 2]

                version_bits = (b1 >> 3) & 0x03
                layer_bits = (b1 >> 1) & 0x03
                bitrate_index = (b2 >> 4) & 0x0F

                # Layer III만 처리
                if layer_bits != 1:
                    return None

                if version_bits == 3:  # MPEG1
                    bitrate_table = MPEG1_L3_BITRATES
                elif version_bits in (0, 2):  # MPEG2 / MPEG2.5
                    bitrate_table = MPEG2_L3_BITRATES
                else:
                    return None

                if bitrate_index == 0 or bitrate_index == 15:
                    return None

                bitrate_kbps = bitrate_table[bitrate_index]
                if bitrate_kbps is None:
                    return None

                return (len(data) - i) * 8 / (bitrate_kbps * 1000)

        return None
    except Exception:
        return None


def decode_text_file(data: bytes) -> str | None:
    """UTF-8 우선, 실패하면 cp949로 재시도(한국어 메모장 파일 대응). 둘 다 실패하면 None."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("cp949")
        except UnicodeDecodeError:
            return None


def normalize_story_text(text: str) -> str:
    """BOM 제거, CRLF/CR → LF, 연속 빈 줄 2개 이상은 1개로 축약, 앞뒤 공백 제거."""
    text = text.lstrip("﻿")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
