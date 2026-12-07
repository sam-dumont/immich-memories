"""pipeline_runs.immich_album_id: the Immich album a run's cut was made into

Revision ID: 0019_run_album
Revises: 0018_attempt_forced
Create Date: 2026-12-07

`runs album`, `generate --create-album` and the run page's Make an album keep the album they made
on the run, so making it again adds to that album by id and never to one found by name.
`delivery_album` stays what it was: the name of the album an upload is filed in. Older rows keep
NULL: their cut has no album yet.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0019_run_album"
down_revision: str | Sequence[str] | None = "0018_attempt_forced"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("immich_album_id", sa.String(), nullable=True),
        schema=migration_schema(),
    )


def downgrade() -> None:
    # A plain DROP COLUMN, never batch mode: batch copies the table, and on SQLite dropping
    # the old pipeline_runs cascades into every run's phases, spans and diagnostics.
    op.drop_column("pipeline_runs", "immich_album_id", schema=migration_schema())
