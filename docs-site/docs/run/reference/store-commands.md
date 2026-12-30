---
title: Store command reference
---

# Store command reference

What each `store` command does, exactly. For the procedure, start with
[Database and backups](../database.md).

## Managing the store

Five routine commands, all under `immich-memories store`. They act on whatever store the config points at
(`IMMICH_MEMORIES_DATABASE_URL`, or `database.url`, or the default SQLite file).

### `store status`

Backend, URL (password shown as `***`), schema, Alembic revision and whether it is at head, the
import record, rows per table, and the file size (SQLite, WAL included) or schema size
(PostgreSQL). It reads the database as it is: it never migrates it, and a SQLite file that does not
exist yet is reported, not created. A SQLite file on NFS, SMB or CIFS gets a warning line.

When the store says it is at head but lacks tables of that schema, a `Missing` line names them.
`preflight` shows the same as an error, and the log says it once each time the app starts. The app repairs nothing
by itself: restore a backup from before it happened, or open an issue with the names of the tables.

### `store migrate`

Upgrade the configured store to this release's schema. `ui`, `generate` and `auto` also upgrade
before writing. An unreleased build (its version ends in `+g` and a commit) upgrades an existing store
only with `store migrate`. The store is first
[copied](../maintenance/upgrading.md#the-app-backs-up-the-store-before-it-upgrades-it); this command
goes on without a copy when that fails, after a warning. `store status`, `store backup`, `config show` and `preflight` load saved settings
without migrating and report an actual/expected revision mismatch. An unreadable settings table
stops configuration loading instead of silently losing overrides.

### `store backup [--to FILE]`

A consistent copy while the app keeps running:

- **SQLite:** `VACUUM INTO`, a compact single file.
- **PostgreSQL:** `pg_dump --format=custom --schema=<schema>`. Only the store's schema, never the
  rest of the database. The row counts and the dump read one snapshot, so the manifest describes
  the file exactly.

Without `--to` the file lands in `~/.immich-memories/backups/store-<UTC time>.db` (or `.dump`).
Beside it goes `<file>.manifest.json`: app version, Alembic revision, backend, schema, rows per table
and when it was taken. Keep the two together; a restore refuses a file without its manifest.
Existing files are never overwritten.

PostgreSQL backups need `pg_dump` on `PATH`, at least as new as the server. The Docker image ships
it (`postgresql-client-19`, which reads PostgreSQL 14 to 19). On a uv/pip install, install
your distribution's `postgresql-client`; without it the command says so and stops.

### `store restore --from FILE [--force]`

Stop the app first: a restore replaces the database under it.

- It refuses a store that holds any row unless you pass `--force`.
- **SQLite:** the backup is copied beside the store file and swapped in, with the old `-wal` and
  `-shm` sidecars removed so they cannot be replayed into it.
- **PostgreSQL:** restore first requires `CREATE` on the database and refuses without changing
  the existing store if that privilege is missing. The store's schema is dropped and `pg_restore` rebuilds it. A backup restores under
  a different schema name too (it is renamed afterwards), as long as the original name is free in
  that database. A schema that holds tables that are not the store's is refused outright, so a
  mistyped `IMMICH_MEMORIES_DATABASE_SCHEMA=public` cannot take Immich with it.
- Afterwards the store is migrated to head and every table's row count is checked against the
  manifest. A backup from an older release restores and then upgrades like any other old store.

A SQLite backup restores into SQLite and a PostgreSQL one into PostgreSQL. To change backend,
restore into the backend the backup came from, then `store copy`.

**A backup file is executable input.** A PostgreSQL archive is a program in disguise: `pg_restore`
runs whatever SQL the archive carries, including `COPY ... TO PROGRAM`. Only restore archives you
made yourself or fully trust; a backup received over email or from someone else's server can run
code on your database host as the database user.

#### Restore in a container {#restore-in-a-container}

In a container the app is the process that holds the store, so `exec` into it is the wrong place.
Stop it and run the restore in a one-off container on the same volumes: Compose's `run --rm`, or a
Kubernetes/Terraform Job after suspending CronJobs and scaling the Deployment to 0.
[Storage and backups](../maintenance/storage-backups.md#restore) has the exact commands and the
restore Job manifest for each deployment type.

On a uv or pip install, stop `immich-memories ui` and run the restore from a shell, outside the time
the daily job fires.

### Moving from SQLite to PostgreSQL: `store copy --to URL`

```bash
immich-memories store copy --to postgresql+psycopg://immich_memories:change-me@postgres:5432/immich_memories
```

The target is migrated to head, then every table is copied in batches, parents before children,
in one transaction. Afterwards each table's row count and a content digest are compared between the
two stores, and any difference fails the command. A target that already holds rows is refused
unless you pass `--force`, which empties it first. `--schema` picks the PostgreSQL schema
(default: the configured one).

Then point `IMMICH_MEMORIES_DATABASE_URL` at the target and restart. The SQLite file stays where it
was; it is your way back. The same command works the other way, PostgreSQL to SQLite
(`--to sqlite:////data/store.db`).
