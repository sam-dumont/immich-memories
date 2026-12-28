"""photo_eyes: where the eyes of a face are on a photo, kept once a photo

Revision ID: 0025_photo_eyes
Revises: 0024_person_bodies
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0025_photo_eyes"
down_revision: str | Sequence[str] | None = "0024_person_bodies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "photo_eyes",
        sa.Column("asset_id", sa.Text(), nullable=False),
        sa.Column("face", sa.Text(), nullable=False),
        sa.Column("made_with", sa.Text(), nullable=False),
        sa.Column("picture", sa.Text(), nullable=False),
        sa.Column("eyes", sa.Text(), nullable=False),
        sa.Column("written_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("asset_id", "face", name=op.f("pk_photo_eyes")),
        schema=migration_schema(),
    )


def downgrade() -> None:
    op.drop_table("photo_eyes", schema=migration_schema())
