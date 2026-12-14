from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict


class BookPage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_no: int
    text: str
    image_url: Optional[str] = None
    thumb_url: Optional[str] = None  # 썸네일 URL. None이면 프런트가 image_url로 폴백(기존 700행)
    audio_url: Optional[str] = None


class BookSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    cover_url: str
    cover_thumb_url: Optional[str] = None  # 표지 썸네일 URL. None이면 프런트가 cover_url로 폴백
    status: str
    page_count: int
    created_at: datetime
    seq: int = 0


class BookDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    page_count: int
    created_at: datetime
    seq: int = 0
    pages: list[BookPage]


class ExportResponse(BaseModel):
    id: str
    status: str
    download_url: str


class ShareResponse(BaseModel):
    share_url: str
