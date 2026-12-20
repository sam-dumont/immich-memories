-- Pruning spent challenges goes through this function, so the service's own role needs no DELETE
-- on used_challenges: a role that can delete a live row can replay a proof. The function is owned
-- by the role that runs the migrations and runs with its rights (SECURITY DEFINER), deletes only
-- what expired more than two minutes ago and takes no argument. Its search_path is pinned so a
-- temporary object cannot stand in for the table. EXECUTE is for the runtime role only
-- (app.migrate.grant_runtime gives it).
CREATE OR REPLACE FUNCTION prune_used_challenges() RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
    DELETE FROM public.used_challenges WHERE expires_on < now() - interval '2 minutes'
$$;
REVOKE ALL ON FUNCTION prune_used_challenges() FROM PUBLIC;

-- Nobody needs temporary tables, and PUBLIC has the right by default. Revoking it needs the
-- database owner (or a superuser); a migration role that is neither skips this with a notice.
DO $$
BEGIN
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'could not revoke TEMPORARY from PUBLIC: run the migration as the database owner';
END
$$;
