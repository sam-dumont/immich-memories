"""pipeline_runs.shot_times: when each shot of a run's film starts, and how long it holds

Revision ID: 0020_run_shot_times
Revises: 0019_run_album
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from immich_memories.db.migrate import migration_schema

revision: str = "0020_run_shot_times"
down_revision: str | Sequence[str] | None = "0019_run_album"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("shot_times", sa.JSON(), nullable=True),
        schema=migration_schema(),
    )


def downgrade() -> None:
    # A plain DROP COLUMN, never batch mode: batch copies the table, and on SQLite dropping
    # the old pipeline_runs cascades into every run's phases, spans and diagnostics.
    op.drop_column("pipeline_runs", "shot_times", schema=migration_schema())
