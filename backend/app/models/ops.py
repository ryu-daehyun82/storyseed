from datetime import datetime
from sqlalchemy import (
    String,
    Integer,
    Boolean,
    Text,
    DateTime,
    Numeric,
    UniqueConstraint,
    Index,
    ForeignKey,
)
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, JSONType, gen_uuid


class PromptVersion(TimestampMixin, Base):
    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint(
            "engine", "name", "version", name="uq_prompt_versions_engine_name_version"
        ),
        Index("ix_prompt_versions_engine_name_is_active", "engine", "name", "is_active"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    engine: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    model_hint: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    changelog: Mapped[str | None] = mapped_column(Text, nullable=True)


class GenerationJob(TimestampMixin, Base):
    __tablename__ = "generation_jobs"
    __table_args__ = (
        Index("ix_generation_jobs_project_id_created_at", "project_id", "created_at"),
        Index("ix_generation_jobs_status", "status"),
        UniqueConstraint(
            "project_id", "idempotency_key", name="uq_generation_jobs_project_idem"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="full")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="QUEUED")
    partial_target: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error_detail: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    total_cost_usd: Mapped[float] = mapped_column(Numeric(10, 6), default=0)
    queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class JobStep(TimestampMixin, Base):
    __tablename__ = "job_steps"
    __table_args__ = (
        Index("ix_job_steps_job_id_started_at", "job_id", "started_at"),
        Index("ix_job_steps_engine_started_at", "engine", "started_at"),
        Index("ix_job_steps_status_started_at", "status", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("generation_jobs.id"), nullable=False
    )
    step_name: Mapped[str] = mapped_column(String(50), nullable=False)
    engine: Mapped[str] = mapped_column(String(50), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    prompt_version_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("prompt_versions.id"), nullable=True
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    input_ref: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    output_ref: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    images_generated: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_seconds: Mapped[float | None] = mapped_column(Numeric(8, 2), nullable=True)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 6), default=0)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class SafetyLog(TimestampMixin, Base):
    __tablename__ = "safety_logs"
    __table_args__ = (
        Index("ix_safety_logs_child_id_created_at", "child_id", "created_at"),
        Index("ix_safety_logs_severity_created_at", "severity", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=gen_uuid)
    job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("generation_jobs.id"), nullable=True
    )
    child_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("children.id"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(30), nullable=False)
    rule: Mapped[str] = mapped_column(String(50), nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    evidence: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=True
    )
