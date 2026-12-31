"""Schema migrations, and the grants that keep the service's own role small.

    SURVEY_MIGRATE_DATABASE_URL=postgresql://owner... SURVEY_RUNTIME_ROLE=survey_runtime \
        python -m app.migrate

Every file in migrations/ runs, in name order, and every file is idempotent. The whole run holds
one session-level advisory lock, so two processes starting on an empty database take turns instead
of racing on CREATE TABLE. With a runtime role named, that role is left with exactly what the
service does and nothing else (see grant_runtime). SURVEY_RESULTS_ROLE does the same for the
private results page's role (see grant_results).
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from scripts.export_csv import COLUMNS

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
MIGRATE_LOCK = 7_302_026  # advisory lock key: one migration run at a time


async def grant_runtime(conn: psycopg.AsyncConnection, role: str) -> None:
    """Give `role` the least the service needs, and take back anything wider.

    - the database: CONNECT, granted to the role itself. PUBLIC may not have it (CloudNativePG's
      databases don't let PUBLIC connect), and the service must not depend on that default.
    - survey_responses: INSERT, and SELECT of the `day` column only (the daily cap counts rows
      for today). It cannot read an answer back, change one or delete one.
    - used_challenges: INSERT only. It cannot read a signature hash or an expiry, and it cannot
      delete a row: pruning goes through prune_used_challenges(), a SECURITY DEFINER function
      (migrations/004_prune_function.sql) that removes only expired rows, so a live spent
      challenge cannot be deleted and replayed.
    """
    who = sql.Identifier(role)  # quoted as an identifier by psycopg, never spliced as text
    database = sql.Identifier(conn.info.dbname)
    connect = sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, who)
    revoke = sql.SQL("REVOKE ALL ON survey_responses, used_challenges FROM {}").format(who)
    answers = sql.SQL("GRANT INSERT, SELECT (day) ON survey_responses TO {}").format(who)
    spent = sql.SQL("GRANT INSERT ON used_challenges TO {}").format(who)
    prune = sql.SQL("GRANT EXECUTE ON FUNCTION prune_used_challenges() TO {}").format(who)
    for statement in (connect, revoke, answers, spent, prune):
        await conn.execute(statement)


async def grant_results(conn: psycopg.AsyncConnection, role: str) -> None:
    """Let `role` (the private results page, app/results.py) read the answers and nothing else.

    SELECT on the exported columns, not on the table: a table grant would also open Postgres's
    system columns, whose transaction numbers tell the order the answers arrived in.
    """
    who = sql.Identifier(role)
    database = sql.Identifier(conn.info.dbname)
    columns = sql.SQL(", ").join(map(sql.Identifier, COLUMNS))
    for statement in (
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, who),
        sql.SQL("REVOKE ALL ON survey_responses, used_challenges FROM {}").format(who),
        sql.SQL("GRANT SELECT ({}) ON survey_responses TO {}").format(columns, who),
    ):
        await conn.execute(statement)


async def apply(dsn: str, runtime_role: str = "", results_role: str = "") -> None:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATE_LOCK,))
        try:
            for migration in sorted(MIGRATIONS.glob("*.sql")):
                await conn.execute(migration.read_text())
            if runtime_role:
                await grant_runtime(conn, runtime_role)
            if results_role:
                await grant_results(conn, results_role)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATE_LOCK,))


def main() -> int:
    dsn = os.environ.get("SURVEY_MIGRATE_DATABASE_URL") or os.environ.get("SURVEY_DATABASE_URL")
    if not dsn:
        sys.stderr.write("Set SURVEY_MIGRATE_DATABASE_URL (or SURVEY_DATABASE_URL)\n")
        return 2
    try:
        roles = (os.environ.get(f"SURVEY_{name}_ROLE", "") for name in ("RUNTIME", "RESULTS"))
        asyncio.run(apply(dsn, *roles))
    except Exception as exc:  # the type only: a driver message can carry connection details
        sys.stderr.write(f"migration failed: {type(exc).__name__}\n")
        return 1
    sys.stderr.write("migrations applied\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
