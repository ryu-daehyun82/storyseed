import boto3
import math
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from botocore.config import Config
from botocore.exceptions import ClientError
from app.core.config import get_settings


class ImmutableKeyError(Exception):
    """Raised when attempting to modify an immutable storage key."""
    pass


class Storage:
    """S3-compatible object storage client with immutability enforcement."""

    def __init__(self):
        settings = get_settings()
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            config=Config(signature_version="s3v4"),
        )

    def ensure_bucket(self) -> None:
        """Create bucket if it does not exist."""
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self.client.create_bucket(Bucket=self.bucket)

    def put_original(self, key: str, data: bytes, content_type: str) -> str:
        """Store original immutable object. Raises ImmutableKeyError if key exists."""
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            raise ImmutableKeyError(f"key already exists: {key}")
        except ClientError as e:
            if e.response["Error"]["Code"] not in ("404", "NoSuchKey"):
                raise
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )
        return key

    def put_derived(self, key: str, data: bytes, content_type: str) -> str:
        """Store derived object (overwrite allowed)."""
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )
        return key

    def get_bytes(self, key: str) -> bytes:
        """Fetch object bytes from storage."""
        resp = self.client.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def presigned_get_url(self, key: str, expires_seconds: int = 600) -> str:
        """Generate presigned GET URL."""
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_seconds,
        )

    def delete_derived(self, key: str) -> None:
        """Delete derived object. Only derived/ keys can be deleted."""
        if not key.startswith("derived/"):
            raise ImmutableKeyError("only derived/ keys can be deleted")
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def purge_original(self, key: str) -> None:
        """
        Purge an original S3 object. This is the ONLY sanctioned path to delete originals
        (retention purge / right-to-erasure). An audit log (SafetyLog) is mandatory at call site.

        Args:
            key: S3 key to purge (must start with "originals/" or "voice/")

        Raises:
            ImmutableKeyError: If key does not start with "originals/" or "voice/"
        """
        if not (key.startswith("originals/") or key.startswith("voice/")):
            raise ImmutableKeyError("only originals/ or voice/ keys can be purged")

        self.client.delete_object(Bucket=self.bucket, Key=key)


def artwork_original_key(child_id: str, artwork_id: str, ext: str) -> str:
    """Generate original artwork storage key."""
    return f"originals/{child_id}/{artwork_id}.{ext}"


def artwork_derived_key(
    child_id: str, artwork_id: str, variant: str, ext: str
) -> str:
    """Generate derived artwork storage key."""
    return f"derived/{child_id}/{artwork_id}/{variant}.{ext}"


MEDIA_URL_PREFIX = "/api/v1/media"
MEDIA_URL_TTL_SECONDS = 60 * 60 * 24 * 14  # 14일 — 선물 공유 링크(14일)와 동일 주기
# 토큰 exp를 이 경계로 양자화해 같은 키의 URL이 7일간 바이트 단위로 동일하게 유지된다.
# 이전에는 exp = now + TTL 이라 응답마다 JWT가 달라졌고, 브라우저는 쿼리스트링까지 포함해
# 캐시 키를 잡으므로 Cache-Control이 무엇이든 캐시가 단 한 번도 적중하지 않았다.
# 최악의 경우(버킷 끝)에도 남은 유효기간(14-7=7일)이 Cache-Control max-age(7일)보다 짧지 않다.
MEDIA_URL_BUCKET_SECONDS = 60 * 60 * 24 * 7
MEDIA_CACHE_MAX_AGE_SECONDS = MEDIA_URL_BUCKET_SECONDS


def _bucketed_expiry(
    expires_seconds: int, bucket_seconds: int = MEDIA_URL_BUCKET_SECONDS
) -> datetime:
    """만료 시각을 고정 버킷 경계에 맞춰 양자화한다(URL 안정화 → 캐시 적중)."""
    now = datetime.now(timezone.utc)
    if bucket_seconds <= 0:
        return now + timedelta(seconds=expires_seconds)
    epoch = int(now.timestamp())
    bucket_start = (epoch // bucket_seconds) * bucket_seconds
    return datetime.fromtimestamp(bucket_start + expires_seconds, tz=timezone.utc)


def media_url(key: str, expires_seconds: int = MEDIA_URL_TTL_SECONDS) -> str:
    """
    같은 출처(same-origin) 미디어 URL을 생성합니다.

    MinIO presigned URL(http://localhost:9000/...)을 그대로 내려주면 HTTPS 공개 데모에서
    mixed content로 차단되고 CORS도 없다. 대신 백엔드 프록시를 경유하는 상대 경로를
    반환해 프런트와 동일 출처를 유지한다.

    Args:
        key: 스토리지 객체 키
        expires_seconds: 서명 토큰 유효 시간 (초)

    토큰 만료 시각은 MEDIA_URL_BUCKET_SECONDS(7일) 경계로 양자화되므로, 같은 키에 대해
    같은 버킷 안에서는 동일한 URL이 나온다. 그래야 브라우저 캐시가 실제로 적중한다.

    Returns:
        상대 경로 미디어 URL (예: /api/v1/media/originals/abc/123.png?t=...)
    """
    if not key:
        return ""

    from app.core.security import create_access_token

    quoted_key = quote(key, safe="/")
    expires_minutes = max(1, math.ceil(expires_seconds / 60))
    token = create_access_token(
        subject=key,
        scope="media",
        expires_minutes=expires_minutes,
        expires_at=_bucketed_expiry(expires_seconds),
    )
    quoted_token = quote(token, safe="")

    return f"{MEDIA_URL_PREFIX}/{quoted_key}?t={quoted_token}"


def voice_original_key(child_id: str, note_id: str, ext: str) -> str:
    """Generate original voice recording storage key."""
    return f"voice/{child_id}/{note_id}.{ext}"


_storage: Storage | None = None


def get_storage() -> Storage:
    """Get or create singleton Storage instance."""
    global _storage
    if _storage is None:
        _storage = Storage()
    return _storage
