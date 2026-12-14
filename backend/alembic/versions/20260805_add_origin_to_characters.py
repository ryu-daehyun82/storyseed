"""add origin to characters (cast lock)

Revision ID: c8d2e3f4a5b6
Revises: b7c1d2e3f4a5
Create Date: 2026-08-05 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "c8d2e3f4a5b6"
down_revision = "b7c1d2e3f4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("characters", schema=None) as batch_op:
        batch_op.add_column(sa.Column("origin", sa.String(length=20), nullable=True))

    # 기존 행은 출처를 알 수 없으므로 'legacy'로 백필한다.
    # 캐스트 판정은 status == 'active' 기준이므로 기존 캐릭터는 그대로 캐스트에 남는다.
    op.execute("UPDATE characters SET origin = 'legacy' WHERE origin IS NULL")


def downgrade() -> None:
    with op.batch_alter_table("characters", schema=None) as batch_op:
        batch_op.drop_column("origin")
