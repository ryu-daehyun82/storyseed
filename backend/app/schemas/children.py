from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChildCreate(BaseModel):
    nickname: str = Field(min_length=1, max_length=50)
    birth_year_month: date
    avatar_key: str | None = None
    reading_level: str | None = None


class ChildUpdate(BaseModel):
    nickname: str | None = Field(default=None, min_length=1, max_length=50)
    birth_year_month: date | None = None
    avatar_key: str | None = None
    reading_level: str | None = None


class ChildResponse(BaseModel):
    id: str
    nickname: str
    birth_year_month: date
    avatar_key: str | None
    reading_level: str | None

    model_config = ConfigDict(from_attributes=True)


class ProfileResponse(BaseModel):
    education_goals: list | None
    safety_level: str | None
    banned_topics: list | None
    approval_mode: bool | None
    tts_voice_pref: str | None
    language: str | None

    model_config = ConfigDict(from_attributes=True)


class ProfileUpdate(BaseModel):
    education_goals: list | None = None
    safety_level: Literal["strict", "standard"] | None = None
    banned_topics: list | None = None
    approval_mode: bool | None = None
    tts_voice_pref: str | None = None
    language: str | None = None
