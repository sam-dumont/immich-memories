"""photo_heads: the heads found on a photo that Immich has no face for, kept once a photo

Revision ID: 0023_photo_heads
Revises: 0022_tracks
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0023_photo_heads"
down_revision: str | Sequence[str] | None = "0022_tracks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    schema = migration_schema()
    op.create_table(
        "photo_heads",
        sa.Column("asset_id", sa.Text(), nullable=False),
        sa.Column("made_with", sa.Text(), nullable=False),
        sa.Column("picture", sa.Text(), nullable=False),
        sa.Column("heads", sa.Text(), nullable=False),
        sa.Column("written_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("asset_id", name=op.f("pk_photo_heads")),
        schema=schema,
    )
    op.create_index(
        op.f("ix_photo_heads_made_with"), "photo_heads", ["made_with"], unique=False, schema=schema
    )


def downgrade() -> None:
    op.drop_table("photo_heads", schema=migration_schema())
