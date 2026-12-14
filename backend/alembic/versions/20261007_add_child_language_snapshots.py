"""add child_language_snapshots (lang_core 언어 샘플 스냅샷)

Revision ID: d9e3f4a5b6c7
Revises: c8d2e3f4a5b6
Create Date: 2026-10-07 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "d9e3f4a5b6c7"
down_revision = "c8d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "child_language_snapshots",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("child_id", sa.String(length=36), nullable=False),
        sa.Column("voice_note_id", sa.String(length=36), nullable=False),
        sa.Column("engine_version", sa.String(length=40), nullable=False),
        sa.Column("register", sa.String(length=30), nullable=False, server_default="spontaneous"),
        sa.Column("age_months", sa.Integer(), nullable=True),
        sa.Column(
            "record",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["child_id"], ["children.id"], ),
        sa.ForeignKeyConstraint(["voice_note_id"], ["voice_notes.id"], ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("voice_note_id", name="uq_child_language_snapshots_voice_note_id"),
    )
    with op.batch_alter_table("child_language_snapshots", schema=None) as batch_op:
        batch_op.create_index("ix_child_language_snapshots_child_id", ["child_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("child_language_snapshots", schema=None) as batch_op:
        batch_op.drop_index("ix_child_language_snapshots_child_id")
    op.drop_table("child_language_snapshots")
