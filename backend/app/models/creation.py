from datetime import datetime
from sqlalchemy import String, Text, Integer, Boolean, DateTime, ForeignKey, Index, UniqueConstraint, Numeric
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, SoftDeleteMixin, JSONType, gen_uuid


class Project(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (
        Index("ix_projects_child_id_status", "child_id", "status"),
        Index("ix_projects_series_id", "series_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False)
    series_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("series.id"), nullable=True)
    title_hint: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    target_page_count: Mapped[int | None] = mapped_column(Integer, default=12)
    options: Mapped[dict | None] = mapped_column(JSONType, default=dict)


class Artwork(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "artworks"
    # 같은 그림을 다른 프로젝트(책)에는 다시 사용할 수 있도록 유니크 범위를 project 단위로 둔다.
    __table_args__ = (
        Index("ix_artworks_project_id", "project_id"),
        Index("ix_artworks_child_id_created_at", "child_id", "created_at"),
        UniqueConstraint("project_id", "content_hash", name="uq_artworks_project_content_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"), nullable=False)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False)
    s3_key_original: Mapped[str] = mapped_column(Text, nullable=False)
    s3_key_normalized: Mapped[str | None] = mapped_column(Text, nullable=True)
    s3_key_thumb: Mapped[str | None] = mapped_column(Text, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    has_face_photo: Mapped[bool | None] = mapped_column(Boolean, default=False)
    understanding: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    # embedding vector(768)는 PG 전환 시 pgvector로 추가(태스크 후속)


class VoiceNote(TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "voice_notes"
    __table_args__ = (
        Index("ix_voice_notes_project_id", "project_id"),
        Index("ix_voice_notes_original_purged_at", "original_purged_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"), nullable=False)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False)
    s3_key_original: Mapped[str] = mapped_column(Text, nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript_confidence: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    understanding: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    original_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
