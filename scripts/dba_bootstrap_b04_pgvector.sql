-- VERA B04-T2: Out-of-Band Superuser Bootstrap for pgvector Extension
-- Must be executed ONCE per database (vera_dev, vera_test) by PostgreSQL superuser
-- (`postgres`) BEFORE running Alembic migration `0004_b04_retrieval`.
--
-- Why out-of-band: PostgreSQL marks `vector` (`pgvector`) with `trusted = false`,
-- so NOSUPERUSER migration roles (`vera_migrator` / `vera_admin` / `vera_test_admin` / `vera_test_owner`)
-- cannot execute `CREATE EXTENSION vector`.

BEGIN;

DO $$
BEGIN
    IF pg_catalog.current_setting('is_superuser') <> 'on' THEN
        RAISE EXCEPTION 'scripts/dba_bootstrap_b04_pgvector.sql must be executed by a PostgreSQL superuser (current_user=%)',
            current_user;
    END IF;
END
$$;

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

DO $$
DECLARE
    v_role text;
    v_db text := pg_catalog.current_database();
BEGIN
    FOREACH v_role IN ARRAY ARRAY[
        'vera_admin',
        'vera_migrator',
        'vera_app',
        'vera_security_owner'
    ]
    LOOP
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_role) THEN
            EXECUTE pg_catalog.format('GRANT USAGE ON SCHEMA public TO %I', v_role);
        END IF;
    END LOOP;

    IF v_db ~ '^.*_test$' THEN
        FOREACH v_role IN ARRAY ARRAY['vera_test_admin', 'vera_test_owner']
        LOOP
            IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_role) THEN
                EXECUTE pg_catalog.format('GRANT USAGE ON SCHEMA public TO %I', v_role);
            END IF;
        END LOOP;
    END IF;
END
$$;

COMMIT;
