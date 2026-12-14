from pydantic import BaseModel, ConfigDict

class ArtworkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    child_id: str
    width: int | None = None
    height: int | None = None
    content_hash: str
    order: int | None = None  # created_at 오름차순 기준 0부터의 이야기 순서
    thumb_url: str | None = None
    original_url: str | None = None
    enhanced_url: str | None = None  # 보정본(enhanced artwork) presigned URL, 아직 없으면 None

class ArtworkCompareResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    original_url: str | None = None
    enhanced_url: str | None = None
    status: str  # "ready" | "pending"

class VoiceNoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    duration_seconds: int
    transcript: str | None = None
