-- Single-use challenges, kept in the database so a restart or a second replica cannot be used to
-- replay a proof. Privacy: only sha256 of the challenge signature is stored, plus an expiry. The
-- service stores that expiry rounded up to the next whole hour (app.store.next_whole_hour), never
-- the exact one: the exact one is the issue moment plus the fixed lifetime of a challenge, an
-- unauthenticated GET that anyone can make without ever submitting, and it would tell whoever
-- reads the table when a visitor opened the page. A proof is refused on the expiry signed inside
-- the challenge, which this column never feeds. Rows are deleted once expired (see
-- 004_prune_function.sql), and nothing links a row here to a survey response (no foreign key, no
-- shared id, and the hash cannot be reversed). Comment-only edit of an applied file: the
-- migration runner re-runs every file on every start and keeps no checksum, and the SQL below
-- is unchanged.
CREATE TABLE IF NOT EXISTS used_challenges (
    sig_hash bytea PRIMARY KEY,
    expires_on timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS used_challenges_expires_on ON used_challenges (expires_on);
