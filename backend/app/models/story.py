from datetime import datetime
from sqlalchemy import String, Integer, DateTime, Text, Boolean, Numeric, BigInteger, Index, UniqueConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, SoftDeleteMixin, JSONType, gen_uuid


class Story(TimestampMixin, Base):
    __tablename__ = "stories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    synopsis: Mapped[str] = mapped_column(Text, nullable=True)
    full_text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(5), default='ko', nullable=False)
    validator_report: Mapped[dict] = mapped_column(JSONType, nullable=True)
    validator_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rewrite_count: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    llm_model: Mapped[str] = mapped_column(String(50), nullable=True)


class StoryPage(TimestampMixin, Base):
    __tablename__ = "story_pages"
    __table_args__ = (
        UniqueConstraint("story_id", "page_no", name="uq_story_pages_story_id_page_no"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    story_id: Mapped[str] = mapped_column(String(36), ForeignKey("stories.id"), nullable=False)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    scene_brief: Mapped[dict] = mapped_column(JSONType, nullable=False)
    emotion_tag: Mapped[str] = mapped_column(String(30), nullable=True)


class Illustration(TimestampMixin, Base):
    __tablename__ = "illustrations"
    __table_args__ = (
        Index("ix_illustrations_story_page_id_is_current", "story_page_id", "is_current"),
        UniqueConstraint("story_page_id", "version", name="uq_illustrations_story_page_id_version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    story_page_id: Mapped[str] = mapped_column(String(36), ForeignKey("story_pages.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    s3_key: Mapped[str] = mapped_column(Text, nullable=False)
    s3_key_thumb: Mapped[str] = mapped_column(Text, nullable=True)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    consistency_score: Mapped[float] = mapped_column(Numeric(4, 3), nullable=True)
    consistency_report: Mapped[dict] = mapped_column(JSONType, nullable=True)
    gen_params: Mapped[dict] = mapped_column(JSONType, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default='accepted', nullable=True)


class AudioTrack(TimestampMixin, Base):
    __tablename__ = "audio_tracks"
    __table_args__ = (
        Index("ix_audio_tracks_story_page_id_is_current", "story_page_id", "is_current"),
        Index("ix_audio_tracks_text_hash", "text_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    story_page_id: Mapped[str] = mapped_column(String(36), ForeignKey("story_pages.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=True)
    s3_key: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    voice_id: Mapped[str] = mapped_column(String(50), nullable=False)
    emotion_profile: Mapped[dict] = mapped_column(JSONType, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class Book(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "books"
    __table_args__ = (
        Index("ix_books_child_id_status_published_at", "child_id", "status", "published_at"),
        Index("ix_books_series_id_series_no", "series_id", "series_no"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"), nullable=False, unique=True)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False)
    series_id: Mapped[str] = mapped_column(String(36), ForeignKey("series.id"), nullable=True)
    series_no: Mapped[int] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    cover_s3_key: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default='review')
    approved_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    bible_snapshot_version: Mapped[int] = mapped_column(Integer, nullable=True)


class BookExport(TimestampMixin, Base):
    __tablename__ = "book_exports"
    __table_args__ = (
        Index("ix_book_exports_book_id_format_profile", "book_id", "format", "profile"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    book_id: Mapped[str] = mapped_column(String(36), ForeignKey("books.id"), nullable=False)
    format: Mapped[str] = mapped_column(String(10), nullable=False)
    profile: Mapped[str] = mapped_column(String(10), nullable=False, default='screen')
    s3_key: Mapped[str] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default='queued')
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
