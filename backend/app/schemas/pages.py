from datetime import datetime

from pydantic import BaseModel, Field


class PageTextUpdateRequest(BaseModel):
    # 낭독 텍스트. 빈 문자열은 쪽을 비워 버리므로 최소 1자를 요구한다.
    # 상한은 조판이 감당하는 범위 — 넘치면 글상자를 벗어난다.
    text: str = Field(min_length=1, max_length=600)


class PageResponse(BaseModel):
    id: str
    page_no: int
    text: str
    edited: bool
    edited_at: datetime | None = None
    illustration_stale: bool
