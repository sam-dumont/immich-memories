from __future__ import annotations

import asyncio
import datetime
import os
from dataclasses import replace

import psycopg
import pytest
from app.migrate import apply as apply_migrations
from app.store import MIGRATIONS, PostgresStore
from psycopg.conninfo import make_conninfo

from tests.conftest import BASE, NEEDS_DB, TEST_DSN, Env

pytestmark = NEEDS_DB
RT_PASSWORD = "rt-test-only"  # noqa: S105 - a throwaway role in the throwaway test database


@pytest.fixture
async def db_env():
    store = PostgresStore(TEST_DSN)
    await store.init()
    await store.init()  # idempotent
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute("TRUNCATE survey_responses, used_challenges")
    yield Env(BASE, store)
    await store.close()


async def test_old_rows_survive_the_setup_migration():
    """A row written before 002 still loads: its setup columns are simply NULL."""
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS survey_responses")
        conn.execute((MIGRATIONS / "001_init.sql").read_text())
        conn.execute(
            "INSERT INTO survey_responses (day, source, interface, uses_other_interface, "
            "uses_scheduler, features, liked_most, missed_most, hurdles, other) "
            "VALUES ('2026-01-01', 'app', 'gui', false, 'no', '{music,titles}', '', '', '', '')"
        )
    await PostgresStore(TEST_DSN).init()
    with psycopg.connect(TEST_DSN) as conn:
        old = conn.execute("SELECT features, install_tier, ram FROM survey_responses").fetchall()
    assert old == [(["music", "titles"], None, None)]


async def test_a_row_from_the_yes_no_gpu_question_survives_the_acceleration_migration():
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS survey_responses")
        for name in ("001_init.sql", "002_setup.sql"):
            conn.execute((MIGRATIONS / name).read_text())
        conn.execute(
            "INSERT INTO survey_responses (day, source, interface, uses_other_interface, "
            "uses_scheduler, features, liked_most, missed_most, hurdles, other, gpu) "
            "VALUES ('2026-01-01', 'app', 'gui', false, 'no', '{}', '', '', '', '', 'yes')"
        )
    await PostgresStore(TEST_DSN).init()
    with psycopg.connect(TEST_DSN) as conn:
        assert conn.execute("SELECT gpu FROM survey_responses").fetchall() == [("yes",)]


def _columns():
    with psycopg.connect(TEST_DSN) as conn:
        return conn.execute("SELECT * FROM survey_responses LIMIT 0").description


def rows():
    with psycopg.connect(TEST_DSN) as conn:
        return conn.execute("SELECT * FROM survey_responses").fetchall()


async def test_row_holds_the_day_and_nothing_time_like(db_env):
    res = await db_env.submit()
    assert res.status_code == 200
    (row,) = rows()
    assert type(row[1]) is datetime.date
    assert row[1] == datetime.datetime.now(datetime.UTC).date()
    assert row[2:4] == ("app", "1.1.2")
    assert row[7] == ["people", "period"]
    cols = [d.name for d in _columns()]
    stored = dict(zip(cols, row, strict=True))
    assert {
        k: stored[k]
        for k in ("install_tier", "music_generation", "cpu_cores", "gpu", "ram", "runs_on")
    } == {
        "install_tier": "gpu",
        "music_generation": "yes",
        "cpu_cores": "9_16",
        "gpu": "nvidia",
        "ram": "17_32",
        "runs_on": "docker",
    }


async def test_table_has_no_timestamp_ip_or_agent_columns(db_env):
    with psycopg.connect(TEST_DSN) as conn:
        cols = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = 'survey_responses'"
        ).fetchall()
    assert not [n for n, t in cols if "timestamp" in t or "time" in t]
    assert not [n for n, _ in cols if n in ("ip", "user_agent", "created_at")]


async def test_honeypot_and_fast_submissions_leave_the_table_empty(db_env):
    await db_env.submit(website="x")
    await db_env.submit(wait=1.0)
    assert rows() == []


def used_rows():
    with psycopg.connect(TEST_DSN) as conn:
        return conn.execute("SELECT * FROM used_challenges").fetchall()


def make_store(**kw):
    return PostgresStore(TEST_DSN, **kw)


async def test_daily_cap_is_enforced_in_the_database(db_env):
    capped = Env(replace(BASE, daily_cap=2), db_env.store)
    codes = [(await capped.submit()).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429]
    assert len(rows()) == 2


async def test_concurrent_submissions_cannot_overshoot_the_cap(db_env):
    store = db_env.store
    from app.schema import Submission

    from tests.conftest import valid_body

    sub = Submission.model_validate({**valid_body(), "altcha": "x"})
    results = await asyncio.gather(*(store.insert(sub, 3) for _ in range(12)))
    assert [r.stored for r in results].count(True) == 3
    assert len(rows()) == 3


async def test_replay_is_refused_across_a_restart(db_env):
    proof = await db_env.solved()
    assert (await db_env.submit(altcha_payload=proof)).status_code == 200
    fresh_store = make_store()
    await fresh_store.init()
    try:
        restarted = Env(BASE, fresh_store)
        assert (await restarted.submit(altcha_payload=proof)).status_code == 400
    finally:
        await fresh_store.close()
    assert len(rows()) == 1


async def test_used_challenges_hold_a_hash_and_an_expiry_and_nothing_else(db_env):
    await db_env.submit()
    (row,) = used_rows()
    with psycopg.connect(TEST_DSN) as conn:
        cols = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'used_challenges' ORDER BY column_name"
        ).fetchall()
    assert [c for (c,) in cols] == ["expires_on", "sig_hash"]
    assert len(bytes(row[0])) == 32  # sha256, not the signature itself


async def test_expired_used_challenges_are_pruned(db_env):
    store = db_env.store
    # Far enough back that rounding up to the whole hour still lands before the prune cutoff.
    past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=3)
    future = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=20)
    assert await store.first_use(b"a" * 32, past)
    assert await store.first_use(b"b" * 32, future)
    assert not await store.first_use(b"b" * 32, future)
    await store.prune_used()
    assert [bytes(r[0]) for r in used_rows()] == [b"b" * 32]


async def test_a_busy_pool_answers_resting_not_a_hang(db_env):
    store = make_store(pool_max=1, pool_timeout_s=0.3)
    await store.init()
    try:
        env = Env(BASE, store)
        proof = await env.solved()
        async with store._pool.connection():  # the only connection is taken
            res = await env.submit(altcha_payload=proof)
        assert res.status_code == 503
        assert "resting" in res.json()["error"]
    finally:
        await store.close()


# M1: the stored expiry is a whole hour, never the second a challenge was issued


async def test_the_spent_challenge_expiry_is_rounded_up_to_a_whole_hour(db_env):
    real = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=20)
    assert await db_env.store.first_use(b"r" * 32, real)
    (row,) = used_rows()
    stored = row[1]
    assert (stored.minute, stored.second, stored.microsecond) == (0, 0, 0)
    assert real <= stored <= real + datetime.timedelta(hours=1)


async def test_a_proof_past_its_signed_expiry_is_still_refused_whatever_the_stored_rounding(db_env):
    expired = Env(replace(BASE, challenge_ttl_s=-5), db_env.store)
    assert (await expired.submit()).status_code == 400
    assert used_rows() == [] and rows() == []


# L3: two cold starts on a fresh database must both come up


def _fresh_schema():
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS survey_responses, used_challenges")


async def test_concurrent_cold_starts_do_not_race_the_migrations():
    for _ in range(5):
        _fresh_schema()
        stores = [make_store() for _ in range(6)]
        results = await asyncio.gather(*(s.init() for s in stores), return_exceptions=True)
        await asyncio.gather(*(s.close() for s in stores), return_exceptions=True)
        assert [r for r in results if isinstance(r, Exception)] == []


# L5: a runtime role that can only do what the service does


@pytest.fixture
def runtime_role():
    name = f"survey_rt_{os.getpid()}"
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute(f"DROP OWNED BY {name}") if _role_exists(conn, name) else None
        conn.execute(f"DROP ROLE IF EXISTS {name}")
        conn.execute(f"CREATE ROLE {name} LOGIN PASSWORD '{RT_PASSWORD}'")
    yield name
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        conn.execute(f"DROP OWNED BY {name}")
        conn.execute(f"DROP ROLE {name}")


def _role_exists(conn, name):
    return conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()


def _as_runtime(role):
    return make_conninfo(TEST_DSN, user=role, password=RT_PASSWORD)


async def test_the_runtime_role_can_serve_and_nothing_more(runtime_role):
    _fresh_schema()
    await apply_migrations(TEST_DSN, runtime_role=runtime_role)
    dsn = _as_runtime(runtime_role)
    store = PostgresStore(dsn, migrate=False)
    await store.init()
    try:
        env = Env(BASE, store)
        assert (await env.submit()).status_code == 200  # insert, cap count, spent challenge
        await store.prune_used()
    finally:
        await store.close()
    forbidden = [
        "SELECT liked_most FROM survey_responses",
        "SELECT * FROM survey_responses",
        "SELECT sig_hash FROM used_challenges",
        "UPDATE survey_responses SET source = 'x'",
        "DELETE FROM survey_responses",
        "TRUNCATE survey_responses",
        "DROP TABLE survey_responses",
        "ALTER TABLE survey_responses ADD COLUMN x text",
        "CREATE TABLE intruder (x int)",
        "UPDATE used_challenges SET expires_on = now()",
        "DELETE FROM used_challenges",
        "DELETE FROM used_challenges WHERE expires_on > now()",
        "SELECT expires_on FROM used_challenges",
    ]
    with psycopg.connect(dsn, autocommit=True) as conn:
        for statement in forbidden:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
    assert len(rows()) == 1


async def test_the_runtime_role_can_connect_where_public_cannot(runtime_role):
    # CloudNativePG's databases don't let PUBLIC connect: the migration grants CONNECT itself.
    _fresh_schema()
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        database = conn.execute("SELECT current_database()").fetchone()[0]
        conn.execute(f'REVOKE CONNECT ON DATABASE "{database}" FROM PUBLIC')
    try:
        await apply_migrations(TEST_DSN, runtime_role=runtime_role)
        with psycopg.connect(_as_runtime(runtime_role), autocommit=True) as conn:
            assert conn.execute("SELECT 1").fetchone() == (1,)
    finally:
        with psycopg.connect(TEST_DSN, autocommit=True) as conn:
            conn.execute(f'GRANT CONNECT ON DATABASE "{database}" TO PUBLIC')
            conn.execute(f'REVOKE CONNECT ON DATABASE "{database}" FROM {runtime_role}')


async def test_the_runtime_role_cannot_run_migrations(runtime_role):
    _fresh_schema()
    await apply_migrations(TEST_DSN, runtime_role=runtime_role)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await apply_migrations(_as_runtime(runtime_role))


async def test_a_store_started_without_migrations_runs_none():
    _fresh_schema()
    store = PostgresStore(TEST_DSN, migrate=False)
    try:
        with pytest.raises(psycopg.errors.UndefinedTable):
            await store.init()  # prune_used finds no table: nothing created it
    finally:
        await store.close()
        await apply_migrations(TEST_DSN)


# L6: the runtime role prunes through a function and cannot delete a live spent challenge


async def test_the_runtime_role_cannot_delete_a_live_challenge_but_pruning_works(runtime_role):
    _fresh_schema()
    await apply_migrations(TEST_DSN, runtime_role=runtime_role)
    owner = PostgresStore(TEST_DSN, migrate=False)
    runtime = PostgresStore(_as_runtime(runtime_role), migrate=False)
    await owner.init()
    await runtime.init()
    try:
        past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=3)
        future = datetime.datetime.now(datetime.UTC) + datetime.timedelta(minutes=20)
        assert await runtime.first_use(b"o" * 32, past)
        assert await runtime.first_use(b"l" * 32, future)
        with psycopg.connect(_as_runtime(runtime_role), autocommit=True) as conn:
            for statement in (
                "DELETE FROM used_challenges WHERE expires_on > now()",
                "DELETE FROM used_challenges",
                "TRUNCATE used_challenges",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
        await runtime.prune_used()
        assert [bytes(r[0]) for r in used_rows()] == [b"l" * 32]  # only the expired one went
        assert not await runtime.first_use(b"l" * 32, future)  # and the live one cannot replay
    finally:
        await owner.close()
        await runtime.close()


async def test_the_prune_function_runs_with_the_owners_rights_and_nobody_elses(runtime_role):
    _fresh_schema()
    await apply_migrations(TEST_DSN, runtime_role=runtime_role)
    with psycopg.connect(TEST_DSN, autocommit=True) as conn:
        (definer, config) = conn.execute(
            "SELECT prosecdef, proconfig FROM pg_proc WHERE proname = 'prune_used_challenges'"
        ).fetchone()
        assert definer is True
        assert any(c.startswith("search_path=") for c in config)  # pinned: no schema hijack
        others = conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = 'nobody_else_here'"
        ).fetchone()
        assert others is None
        conn.execute("CREATE ROLE nobody_else_here")
        try:
            allowed = conn.execute(
                "SELECT has_function_privilege('nobody_else_here', 'prune_used_challenges()', 'EXECUTE')"
            ).fetchone()[0]
        finally:
            conn.execute("DROP ROLE nobody_else_here")
    assert allowed is False  # EXECUTE is not left on PUBLIC


async def test_nobody_can_create_temporary_tables_through_public(runtime_role):
    _fresh_schema()
    await apply_migrations(TEST_DSN, runtime_role=runtime_role)
    with (
        psycopg.connect(_as_runtime(runtime_role), autocommit=True) as conn,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        conn.execute("CREATE TEMP TABLE scratch (x int)")
