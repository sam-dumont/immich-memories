"""Dump survey_responses to CSV on stdout.

SURVEY_DATABASE_URL=postgresql://... uv run --project survey python survey/scripts/export_csv.py
"""

from __future__ import annotations

import csv
import os
import sys
from collections.abc import Iterable, Sequence
from typing import TextIO

import psycopg

COLUMNS = [
    "id",
    "day",
    "source",
    "version",
    "interface",
    "uses_other_interface",
    "uses_scheduler",
    "features",
    "liked_most",
    "missed_most",
    "hurdles",
    "other",
    "install_tier",
    "music_generation",
    "cpu_cores",
    "gpu",
    "ram",
    "runs_on",
]
QUERY = (
    "SELECT id, day, source, version, interface, uses_other_interface, uses_scheduler, "
    "features, liked_most, missed_most, hurdles, other, "
    "install_tier, music_generation, cpu_cores, gpu, ram, runs_on "
    "FROM survey_responses ORDER BY day, id"
)


FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def neutralise(value: object) -> object:
    """Free text comes from strangers: a cell that starts like a formula gets a leading quote, so
    a spreadsheet shows it as text instead of running it (=HYPERLINK, =cmd|...). report.py takes
    the quote off again for display."""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        return "'" + value
    return value


FREE_TEXT = {"liked_most", "missed_most", "hurdles", "other"}


def free_text(value: object) -> object:
    """Every non-empty answer gets a leading quote, not only one that starts like a formula: in a
    `;` or `,` locale a formula can sit after a separator, a tab or a line break inside the cell.
    report.py takes exactly one quote off again, so a respondent's own quote survives."""
    return "'" + value if isinstance(value, str) and value else value


def cell(value: object) -> object:
    return neutralise("|".join(value) if isinstance(value, list) else value)


def write_rows(out: TextIO, rows: Iterable[Sequence[object]]) -> None:
    """The header and the rows, every cell quoted so no separator splits one."""
    writer = csv.writer(out, quoting=csv.QUOTE_ALL)
    writer.writerow(COLUMNS)
    for values in rows:
        writer.writerow(
            [
                free_text(v) if name in FREE_TEXT else cell(v)
                for name, v in zip(COLUMNS, values, strict=True)
            ]
        )


def main() -> int:
    dsn = os.environ.get("SURVEY_DATABASE_URL")
    if not dsn:
        sys.stderr.write("Set SURVEY_DATABASE_URL\n")
        return 2
    with psycopg.connect(dsn) as conn:
        write_rows(sys.stdout, conn.execute(QUERY))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
