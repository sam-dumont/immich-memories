"""album_runs: which album each selection-only run built, and what it chose

Revision ID: 0019_album_runs
Revises: 0018_attempt_forced
Create Date: 2026-12-03

A run made with `--no-render --create-album` records the album it joined (or made) and the
asset ids its cut chose. Every later selection reads it and excludes those assets from the
pool: the same pictures must not be picked for two different albums. The row dies with its
run, so the exclusion is permanent for the life of the run and nothing more.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0019_album_runs"
down_revision: str | Sequence[str] | None = "0018_attempt_forced"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "album_runs",
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("album_name", sa.Text(), nullable=False),
        sa.Column("album_id", sa.String(), nullable=True),
        sa.Column("asset_ids", sa.JSON(), nullable=False),
        sa.Column("memory_key", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_album_runs")),
        schema=migration_schema(),
    )


def downgrade() -> None:
    op.drop_table("album_runs", schema=migration_schema())
