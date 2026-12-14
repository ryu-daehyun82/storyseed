"""artwork unique scope to project

Revision ID: a1b2c3d4e5f6
Revises: 1608ae53912e
Create Date: 2026-08-03 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = "a1b2c3d4e5f6"
down_revision = "1608ae53912e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("artworks", schema=None) as batch_op:
        batch_op.drop_constraint("uq_artworks_child_content_hash", type_="unique")
        batch_op.create_unique_constraint("uq_artworks_project_content_hash", ["project_id", "content_hash"])


def downgrade() -> None:
    with op.batch_alter_table("artworks", schema=None) as batch_op:
        batch_op.drop_constraint("uq_artworks_project_content_hash", type_="unique")
        batch_op.create_unique_constraint("uq_artworks_child_content_hash", ["child_id", "content_hash"])
