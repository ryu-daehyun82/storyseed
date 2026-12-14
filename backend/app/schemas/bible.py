"""Pydantic schemas for bible operations."""

from datetime import datetime

from pydantic import BaseModel, Field, ConfigDict


class CharacterCreate(BaseModel):
    """Schema for creating a character."""
    name: str = Field(min_length=1, max_length=100)
    kind: str | None = None
    immutable: dict = Field(default_factory=dict)
    mutable: dict = Field(default_factory=dict)


class CharacterResponse(BaseModel):
    """Schema for character response."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    kind: str | None = None
    immutable: dict
    mutable: dict
    status: str
    origin: str | None = None
    ref_image_urls: list[str] = Field(default_factory=list)


class CharacterMutableUpdate(BaseModel):
    """Schema for updating character mutable fields."""
    mutable: dict


class CharacterCanonUpdate(BaseModel):
    """Schema for parent-mode canonical (immutable+mutable) character edit."""
    immutable: dict | None = None
    mutable: dict | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    kind: str | None = None


class CharacterCanonResponse(CharacterResponse):
    """Character response plus the audit snapshot version created by the edit."""
    snapshot_version: int | None = None


class CharacterImagesResponse(BaseModel):
    """Reference image list for a character."""
    id: str
    ref_image_urls: list[str] = Field(default_factory=list)
    ref_image_count: int = 0


class ReusableCharacter(BaseModel):
    """A character reusable across books (persona catalog entry)."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    kind: str | None = None
    immutable: dict = Field(default_factory=dict)
    mutable: dict = Field(default_factory=dict)
    origin: str | None = None
    ref_image_urls: list[str] = Field(default_factory=list)
    used_in_books: int = 0
    last_used_at: datetime | None = None


class ReusableCharacterList(BaseModel):
    """Envelope for the reusable character list."""
    characters: list[ReusableCharacter] = Field(default_factory=list)


class BibleResponse(BaseModel):
    """Schema for bible response."""
    model_config = ConfigDict(from_attributes=True)

    child_id: str
    version: int
    style_profile: dict
    tone_profile: dict
    characters: list[CharacterResponse]


class SeriesCreate(BaseModel):
    """Schema for creating a series."""
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None


class SeriesResponse(BaseModel):
    """Schema for series response."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str | None = None
    book_count: int
