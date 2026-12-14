"""아동 언어 샘플 스냅샷 — 음성 메모 한 건당 lang_core 분석 레코드 하나(설계서 §4.5).

보호자 화면에 노출하지 않는다. 책 난이도 적응과(밴드 확보 후) 언어치료 AI 내보내기(동의 하에)에만 쓴다.
원문(transcript)은 복제하지 않고 voice_note_id 로 가리킨다."""
from sqlalchemy import ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, JSONType, TimestampMixin, gen_uuid


class ChildLanguageSnapshot(TimestampMixin, Base):
    __tablename__ = "child_language_snapshots"
    __table_args__ = (
        Index("ix_child_language_snapshots_child_id", "child_id"),
        UniqueConstraint("voice_note_id", name="uq_child_language_snapshots_voice_note_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    child_id: Mapped[str] = mapped_column(String(36), ForeignKey("children.id"), nullable=False)
    voice_note_id: Mapped[str] = mapped_column(String(36), ForeignKey("voice_notes.id"), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(40), nullable=False)
    register: Mapped[str] = mapped_column(String(30), nullable=False, default="spontaneous")
    age_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    record: Mapped[dict] = mapped_column(JSONType, nullable=False)
