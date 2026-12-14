from sqlalchemy import String, Integer, DateTime, Text, Index, UniqueConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, SoftDeleteMixin, JSONType, gen_uuid


class StoryBible(TimestampMixin, Base):
    __tablename__ = "story_bibles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False, unique=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    style_profile: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=True)
    tone_profile: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=True)
    updated_by_job_id: Mapped[str] = mapped_column(String(36), ForeignKey("generation_jobs.id"), nullable=True)


class StoryBibleSnapshot(TimestampMixin, Base):
    __tablename__ = "story_bible_snapshots"
    __table_args__ = (
        Index("ix_story_bible_snapshots_story_bible_id_version", "story_bible_id", "version"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    story_bible_id: Mapped[str] = mapped_column(String(36), ForeignKey("story_bibles.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONType, nullable=False)


class Character(TimestampMixin, Base):
    __tablename__ = "characters"
    __table_args__ = (
        Index("ix_characters_story_bible_id_status", "story_bible_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    # embedding vector(768) is planned for PG transition with pgvector
    story_bible_id: Mapped[str] = mapped_column(String(36), ForeignKey("story_bibles.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=True)
    canonical_desc: Mapped[dict] = mapped_column(JSONType, nullable=False)
    ref_image_s3_keys: Mapped[list] = mapped_column(JSONType, default=list, nullable=True)
    source_artwork_id: Mapped[str] = mapped_column(String(36), ForeignKey("artworks.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default='active', nullable=True)
    first_seen_book_id: Mapped[str] = mapped_column(String(36), ForeignKey("books.id"), nullable=True)
    # 이름의 출처: speech(아이 발화) / vision(그림분석 추측) / manual(부모 직접) / preset / legacy(도입 이전 행)
    origin: Mapped[str] = mapped_column(String(20), default='manual', nullable=True)


class Series(TimestampMixin, Base):
    __tablename__ = "series"
    __table_args__ = (
        Index("ix_series_child_id", "child_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    cover_s3_key: Mapped[str] = mapped_column(Text, nullable=True)
    book_count: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
