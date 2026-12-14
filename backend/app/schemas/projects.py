from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

# 프리셋 교훈 12종 — 프런트(lib/lessons.ts)와 반드시 동일해야 한다
LESSON_TAGS = ["나눔", "용기", "정직", "배려", "인내", "감사", "우정", "정리정돈", "안전", "도전", "경청", "약속지키기"]
MAX_LESSON_TAGS = 3

# 책 페이지 수 선택지 — 프런트(lib/pageCount.ts)와 반드시 동일해야 한다.
# 실측(AI Hub 그림책 689권): 12~15쪽 0권 / 16~19쪽 50.5% / 20~23쪽 29.8%.
# 16·20 두 값으로 실제 그림책의 80%를 덮는다. 기본값 12는 기존 동작·비용 보존을 위해 유지한다.
ALLOWED_PAGE_COUNTS = (12, 16, 20)
DEFAULT_PAGE_COUNT = 12
PageCount = Literal[12, 16, 20]


class LessonInput(BaseModel):
    tags: list[str] = Field(default_factory=list)
    custom: str | None = Field(None, max_length=200)


class ProjectCreateRequest(BaseModel):
    title_hint: str | None = Field(None, max_length=200)
    artwork_mode: Literal["preserve", "enhance", "both"] | None = None  # 원화 보존 모드, None이면 기본값 both
    lesson: LessonInput | None = None  # 이번 이야기에 담고 싶은 교훈
    target_page_count: PageCount | None = None  # 책 페이지 수 12/16/20, None이면 기본 12


class ProjectPatchRequest(BaseModel):
    artwork_mode: Literal["preserve", "enhance", "both"] | None = None
    lesson: LessonInput | None = None  # 이번 이야기에 담고 싶은 교훈
    target_page_count: PageCount | None = None  # 책 페이지 수 12/16/20, None이면 기본 12


class ProjectFromArtworksRequest(BaseModel):
    """이미 올린 원화를 재사용해 새 이야기(프로젝트)를 만든다."""
    artwork_ids: list[str] = Field(..., min_length=1)   # 빈 배열은 422
    title_hint: str | None = Field(None, max_length=200)
    artwork_mode: Literal["preserve", "enhance", "both"] | None = None
    lesson: LessonInput | None = None
    target_page_count: PageCount | None = None  # 책 페이지 수 12/16/20, None이면 기본 12


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    child_id: str
    title_hint: str | None = None
    status: str
    target_page_count: int | None = None
    created_at: datetime | None = None
    artwork_mode: str | None = None
    lesson: dict | None = None


class ProjectFromArtworksResponse(BaseModel):
    id: str
    artwork_count: int


def normalize_lesson(lesson) -> dict | None:
    """LessonInput(또는 None)을 options에 저장할 dict로 정규화.
    - 프리셋에 없는 태그는 무시, 중복 제거, 최대 3개까지만 유지(입력 순서 보존)
    - custom은 좌우 공백 제거, 빈 문자열이면 None
    - tags·custom이 모두 비면 None(= 교훈 미지정)을 반환한다."""
    if lesson is None:
        return None

    if isinstance(lesson, dict):
        tags = lesson.get("tags") or []
        custom = lesson.get("custom")
    else:
        tags = getattr(lesson, "tags", None) or []
        custom = getattr(lesson, "custom", None)

    seen = set()
    normalized_tags = []
    for tag in tags:
        if tag in LESSON_TAGS and tag not in seen:
            seen.add(tag)
            normalized_tags.append(tag)
            if len(normalized_tags) >= MAX_LESSON_TAGS:
                break

    normalized_custom = None
    if custom:
        stripped = custom.strip()
        if stripped:
            normalized_custom = stripped

    if not normalized_tags and not normalized_custom:
        return None

    # 규약: tags 키는 항상 포함(빈 리스트 가능), custom은 있을 때만 포함
    result: dict = {"tags": normalized_tags}
    if normalized_custom:
        result["custom"] = normalized_custom
    return result
