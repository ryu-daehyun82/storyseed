"""미디어 스트리밍 라우터.

스토리지 객체를 백엔드 경유(같은 출처)로 제공한다.
프런트가 상대 경로 `/api/v1/media/...`로 요청하므로 HTTPS 공개 데모에서
mixed content 차단·CORS 문제가 발생하지 않는다.
"""

import io
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from jose.exceptions import JWTError
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError

from app.core.storage import MEDIA_CACHE_MAX_AGE_SECONDS, get_storage
from app.core.security import decode_token
from app.core.logging import get_logger

router = APIRouter(prefix="/api/v1/media", tags=["media"])

logger = get_logger(__name__)


def _content_type(key: str) -> str:
    """파일 확장자에서 MIME 타입을 추측합니다.

    Args:
        key: 스토리지 객체 키

    Returns:
        MIME 타입 문자열
    """
    ext_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".ogg": "audio/ogg",
        ".pdf": "application/pdf",
        ".json": "application/json",
        ".txt": "text/plain",
    }

    ext = key.lower().split(".")[-1]
    ext_lower = f".{ext}"
    return ext_map.get(ext_lower, "application/octet-stream")


@router.get("/{key:path}")
def get_media(key: str, t: Optional[str] = Query(default=None)) -> StreamingResponse:
    """미디어 객체를 스트리밍 응답으로 반환합니다.

    경로 안전성 → 서명 토큰 검증 → 스토리지 접근 순서로 처리한다.

    Args:
        key: 스토리지 객체 키 (경로 매개변수)
        t: 미디어 접근 서명 토큰 (쿼리 매개변수)

    Returns:
        스토리지 객체의 StreamingResponse

    Raises:
        HTTPException: 400 경로 안전성 검증 실패
        HTTPException: 403 토큰 누락/만료/키 불일치
        HTTPException: 404 미디어 없음
        HTTPException: 503 미디어 스토리지 사용 불가 (스토리지 장애 등)
    """
    # 1. 경로 안전성 검증 (경로 탈출 방지)
    if not key or ".." in key or key.startswith("/") or "\\" in key:
        raise HTTPException(status_code=400, detail="Invalid media key")

    # 2. 서명 토큰 검증
    if not t:
        raise HTTPException(status_code=403, detail="Missing media token")

    try:
        payload = decode_token(t)
    except JWTError:
        raise HTTPException(status_code=403, detail="Invalid or expired media token")

    if payload.get("scope") != "media":
        raise HTTPException(status_code=403, detail="Invalid or expired media token")

    if payload.get("sub") != key:
        raise HTTPException(status_code=403, detail="Token does not match requested key")

    # 3. 스토리지에서 미디어 가져오기
    try:
        storage = get_storage()
        data = storage.get_bytes(key)
    except HTTPException:
        raise
    except ClientError as exc:
        # 키가 실제로 없을 때만 404. 그 밖의 S3 오류(권한·버킷 접근 불가 등)를 404로 뭉개면
        # 스토리지 장애가 "이미지 없음"으로 오진되어 원인 추적이 불가능해진다.
        error_code = exc.response.get("Error", {}).get("Code") if exc.response else None
        http_status = (
            exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if exc.response
            else None
        )
        if error_code in ("404", "NoSuchKey", "NoSuchBucket") or http_status == 404:
            raise HTTPException(status_code=404, detail="Media not found")
        logger.error("미디어 스토리지 접근 실패 (key=%s): %s", key, exc)
        raise HTTPException(status_code=503, detail="Media storage unavailable")
    except (EndpointConnectionError, ConnectTimeoutError) as exc:
        logger.error("미디어 스토리지 접근 실패 (key=%s): %s", key, exc)
        raise HTTPException(status_code=503, detail="Media storage unavailable")
    except Exception as exc:
        logger.error("미디어 스토리지 접근 실패 (key=%s): %s", key, exc)
        raise HTTPException(status_code=503, detail="Media storage unavailable")

    # 스토리지 키는 불변(삽화는 v{N} 버전 키, 책 페이지는 story별 고정 키)이라 immutable 안전.
    # max-age는 서명 토큰 버킷(7일)과 같아 토큰이 만료된 뒤에도 캐시가 남는 구간이 없다.
    return StreamingResponse(
        io.BytesIO(data),
        media_type=_content_type(key),
        headers={
            "Cache-Control": f"private, max-age={MEDIA_CACHE_MAX_AGE_SECONDS}, immutable",
            "Content-Length": str(len(data)),
        },
    )
