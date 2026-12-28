"""person_bodies: where a person stands on a photo and their outline, kept once a photo

Revision ID: 0024_person_bodies
Revises: 0023_photo_heads
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0024_person_bodies"
down_revision: str | Sequence[str] | None = "0023_photo_heads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "person_bodies",
        sa.Column("asset_id", sa.Text(), nullable=False),
        sa.Column("face", sa.Text(), nullable=False),
        sa.Column("made_with", sa.Text(), nullable=False),
        sa.Column("picture", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("written_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("asset_id", "face", name=op.f("pk_person_bodies")),
        schema=migration_schema(),
    )


def downgrade() -> None:
    op.drop_table("person_bodies", schema=migration_schema())
