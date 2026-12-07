-- =====================================================================
-- Application vs maintenance roles
--
-- The application role runs the API and ordinary jobs (expiry, draft
-- cleanup, partition ensure). Prune drops partitions and bypasses the
-- append-only trigger by design, so EXECUTE on prune_history_partitions
-- is granted only to the maintenance role.
-- =====================================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'approval_app') THEN
        CREATE ROLE approval_app LOGIN PASSWORD 'approval_app';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'approval_maint') THEN
        CREATE ROLE approval_maint LOGIN PASSWORD 'approval_maint';
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO approval_app, approval_maint',
        current_database()
    );
END
$$;

GRANT USAGE ON SCHEMA public TO approval_app, approval_maint;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public
    TO approval_app, approval_maint;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public
    TO approval_app, approval_maint;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public
    TO approval_app, approval_maint;

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO approval_app, approval_maint;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO approval_app, approval_maint;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO approval_app, approval_maint;

-- Prune is maintenance-only.
REVOKE EXECUTE ON FUNCTION prune_history_partitions(integer, boolean) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION prune_history_partitions(integer, boolean) FROM approval_app;
GRANT EXECUTE ON FUNCTION prune_history_partitions(integer, boolean) TO approval_maint;
