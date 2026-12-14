from datetime import datetime, date
from sqlalchemy import String, Text, Boolean, DateTime, Date, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, SoftDeleteMixin, JSONType, gen_uuid


class User(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(50), unique=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_provider: Mapped[str] = mapped_column(String(20), nullable=False, default="email")
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    pin_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    locale: Mapped[str | None] = mapped_column(String(10), default="ko-KR")
    consent_marketing: Mapped[bool | None] = mapped_column(Boolean, default=False)
    consent_child_data_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    role: Mapped[str | None] = mapped_column(String(20), default="parent")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Child(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "children"
    __table_args__ = (
        Index("ix_children_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False)
    nickname: Mapped[str] = mapped_column(String(50), nullable=False)
    birth_year_month: Mapped[date] = mapped_column(Date, nullable=False)
    avatar_key: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reading_level: Mapped[str | None] = mapped_column(String(10), default="auto")


class ChildProfile(TimestampMixin, Base):
    __tablename__ = "child_profiles"

    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), primary_key=True)
    education_goals: Mapped[list | None] = mapped_column(JSONType, default=list)
    safety_level: Mapped[str | None] = mapped_column(String(10), default="standard")
    banned_topics: Mapped[list | None] = mapped_column(JSONType, default=list)
    approval_mode: Mapped[bool | None] = mapped_column(Boolean, default=False)  # 기본 꺼짐(테스터 편의) — 부모가 안전 설정에서 켤 수 있음
    tts_voice_pref: Mapped[str | None] = mapped_column(String(30), default="warm_female")
    language: Mapped[str | None] = mapped_column(String(5), default="ko")
