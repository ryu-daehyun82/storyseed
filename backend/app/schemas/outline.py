"""아웃라인(챕터 개입) API 스키마."""

from typing import Literal

from pydantic import BaseModel, Field


class OutlineOption(BaseModel):
    """아웃라인 챕터의 선택지."""

    id: str
    label: str
    emoji: str = "✨"


class OutlineChapterResponse(BaseModel):
    """아웃라인 챕터 응답."""

    index: int
    title: str
    summary: str
    beat: str
    options: list[OutlineOption] = Field(default_factory=list)


class OutlineResponse(BaseModel):
    """아웃라인 전체 응답."""

    status: Literal["awaiting_input", "confirmed"] = "awaiting_input"
    chapters: list[OutlineChapterResponse] = Field(default_factory=list)


class InterventionItem(BaseModel):
    """아이/부모의 챕터 개입 1건."""

    chapter_index: int = Field(ge=0, le=7)
    choice_id: str | None = None
    text: str | None = Field(default=None, max_length=200)
    by: Literal["child", "parent"] = "child"


class ConfirmRequest(BaseModel):
    """아웃라인 확정 요청(개입한 챕터만 담는 sparse 배열)."""

    interventions: list[InterventionItem] = Field(default_factory=list, max_length=8)
