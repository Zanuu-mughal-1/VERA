-- VERA B02 Disposable *_test Database Test-Role Bootstrap Script
--
-- Execution authority: PostgreSQL cluster DBA (e.g., postgres), run ONLY on *_test databases.
-- NEVER execute in production or on vera_dev.
-- Zero embedded or CLI-argument passwords: set distinct passwords interactively via psql \password.
-- Strict isolation design:
--   * Test roles NEVER receive membership in development/non-test vera_admin.
--   * Test migrations on *_test DBs run under dedicated NOLOGIN schema owner vera_test_owner.
--   * vera_test_admin (INHERIT TRUE, SET TRUE on vera_test_owner) executes *_test migrations.
--   * vera_test_noinherit_op (NOINHERIT, INHERIT FALSE, SET TRUE on vera_test_owner) acts as
--     the negative-test role proving SET ROLE does not grant inherited USAGE privileges.
--   * Zero REVOKE ... CASCADE is used.

BEGIN;

DO $$
DECLARE
    v_db text := pg_catalog.current_database();
    v_rec record;
    v_bad_members text[];
    v_noinherit_attr boolean;
BEGIN
    IF pg_catalog.current_setting('is_superuser') <> 'on' THEN
        RAISE EXCEPTION 'dba_bootstrap_test_roles_b02.sql must be executed by a PostgreSQL SUPERUSER';
    END IF;

    -- Fail closed outside disposable *_test databases
    IF v_db NOT LIKE '%\_test' ESCAPE '\' THEN
        RAISE EXCEPTION 'Refusing to provision test roles on non-_test database: %', v_db;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_admin') THEN
        RAISE EXCEPTION 'Missing prerequisite role vera_admin; run scripts/dba_bootstrap_b02.sql first';
    END IF;

    -- 1. Dedicated *_test schema owner (completely separate from dev vera_admin)
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_owner') THEN
        CREATE ROLE vera_test_owner NOLOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_test_owner WITH NOLOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    -- 2. Non-superuser test administrator (INHERIT TRUE, SET TRUE on vera_test_owner only)
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_admin') THEN
        CREATE ROLE vera_test_admin LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_test_admin WITH LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    -- 3. Negative-test role: explicitly NOINHERIT + INHERIT FALSE, SET TRUE on vera_test_owner
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_noinherit_op') THEN
        CREATE ROLE vera_test_noinherit_op LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_test_noinherit_op WITH LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    -- 4. Strip any sub-memberships & enforce zero overlap with dev vera_admin / vera_rls_reader / vera_security_owner
    FOR v_rec IN
        WITH RECURSIVE test_sub(group_oid, member_oid, depth) AS (
            SELECT am.roleid, am.member, 1
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            WHERE r.rolname IN ('vera_test_admin', 'vera_test_noinherit_op')
            UNION
            SELECT am.roleid, am.member, ts.depth + 1
            FROM test_sub ts
            JOIN pg_catalog.pg_auth_members am ON am.roleid = ts.member_oid
        )
        SELECT DISTINCT r.rolname AS group_role, m.rolname AS member_role, ts.depth
        FROM test_sub ts
        JOIN pg_catalog.pg_roles r ON r.oid = ts.group_oid
        JOIN pg_catalog.pg_roles m ON m.oid = ts.member_oid
        ORDER BY ts.depth DESC, r.rolname, m.rolname
    LOOP
        EXECUTE pg_catalog.format('REVOKE %I FROM %I', v_rec.group_role, v_rec.member_role);
    END LOOP;

    FOR v_rec IN
        SELECT DISTINCT r.rolname AS group_role, m.rolname AS member_role
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname IN ('vera_admin', 'vera_rls_reader', 'vera_security_owner')
          AND m.rolname IN ('vera_test_owner', 'vera_test_admin', 'vera_test_noinherit_op')
    LOOP
        EXECUTE pg_catalog.format('REVOKE %I FROM %I', v_rec.group_role, v_rec.member_role);
    END LOOP;

    -- Enforce exclusive allowlist on vera_test_owner (vera_test_admin & vera_test_noinherit_op only)
    FOR v_rec IN
        SELECT DISTINCT m.rolname AS member_role
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_test_owner'
          AND m.rolname NOT IN ('vera_test_admin', 'vera_test_noinherit_op')
    LOOP
        EXECUTE pg_catalog.format('REVOKE vera_test_owner FROM %I', v_rec.member_role);
    END LOOP;

    -- Normalize vera_test_admin -> vera_test_owner (ADMIN FALSE, INHERIT TRUE, SET TRUE)
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_test_owner'
          AND m.rolname = 'vera_test_admin'
          AND am.admin_option IS TRUE
    ) THEN
        REVOKE ADMIN OPTION FOR vera_test_owner FROM vera_test_admin;
    END IF;
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_test_owner'
          AND m.rolname = 'vera_test_admin'
          AND (am.inherit_option IS FALSE OR am.set_option IS FALSE)
    ) THEN
        REVOKE vera_test_owner FROM vera_test_admin;
    END IF;
    GRANT vera_test_owner TO vera_test_admin WITH ADMIN FALSE, INHERIT TRUE, SET TRUE;

    -- Normalize vera_test_noinherit_op -> vera_test_owner (ADMIN FALSE, INHERIT FALSE, SET TRUE)
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_test_owner'
          AND m.rolname = 'vera_test_noinherit_op'
          AND am.admin_option IS TRUE
    ) THEN
        REVOKE ADMIN OPTION FOR vera_test_owner FROM vera_test_noinherit_op;
    END IF;
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_test_owner'
          AND m.rolname = 'vera_test_noinherit_op'
          AND (am.inherit_option IS TRUE OR am.set_option IS FALSE)
    ) THEN
        REVOKE vera_test_owner FROM vera_test_noinherit_op;
    END IF;
    GRANT vera_test_owner TO vera_test_noinherit_op WITH ADMIN FALSE, INHERIT FALSE, SET TRUE;

    -- 5. Fail-closed recursive closure assertions
    WITH RECURSIVE reach_restricted(role_oid, member_oid) AS (
        SELECT am.roleid, am.member
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        WHERE r.rolname IN ('vera_admin', 'vera_rls_reader', 'vera_security_owner')
        UNION
        SELECT rr.role_oid, am.member
        FROM reach_restricted rr
        JOIN pg_catalog.pg_auth_members am ON am.roleid = rr.member_oid
    )
    SELECT pg_catalog.array_agg(DISTINCT m.rolname ORDER BY m.rolname)
    INTO v_bad_members
    FROM reach_restricted rr
    JOIN pg_catalog.pg_roles m ON m.oid = rr.member_oid
    WHERE m.rolname IN ('vera_test_owner', 'vera_test_admin', 'vera_test_noinherit_op');

    IF v_bad_members IS NOT NULL THEN
        RAISE EXCEPTION 'Test roles cannot reach vera_admin, vera_rls_reader, or vera_security_owner: %', v_bad_members;
    END IF;

    WITH RECURSIVE reach_test_owner(role_oid, member_oid) AS (
        SELECT am.roleid, am.member
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        WHERE r.rolname = 'vera_test_owner'
        UNION
        SELECT rto.role_oid, am.member
        FROM reach_test_owner rto
        JOIN pg_catalog.pg_auth_members am ON am.roleid = rto.member_oid
    )
    SELECT pg_catalog.array_agg(DISTINCT m.rolname ORDER BY m.rolname)
    INTO v_bad_members
    FROM reach_test_owner rto
    JOIN pg_catalog.pg_roles m ON m.oid = rto.member_oid
    WHERE m.rolname NOT IN ('vera_test_admin', 'vera_test_noinherit_op');

    IF v_bad_members IS NOT NULL THEN
        RAISE EXCEPTION 'Unauthorized roles can reach vera_test_owner: %', v_bad_members;
    END IF;

    SELECT rolinherit INTO v_noinherit_attr
    FROM pg_catalog.pg_roles
    WHERE rolname = 'vera_test_noinherit_op';

    IF v_noinherit_attr IS NOT FALSE THEN
        RAISE EXCEPTION 'vera_test_noinherit_op must remain NOINHERIT (rolinherit=false)';
    END IF;

    -- 6. Strictly isolate test-database CONNECT and schema ownership to vera_test_owner
    EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM PUBLIC', v_db);
    EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM vera_admin, vera_security_owner, vera_rls_reader, vera_test_owner', v_db);
    FOR v_rec IN
        SELECT rolname
        FROM pg_catalog.pg_roles
        WHERE rolcanlogin IS TRUE
          AND rolsuper IS FALSE
          AND rolname NOT IN ('vera_test_admin', 'vera_test_noinherit_op', 'vera_app')
    LOOP
        EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM %I', v_db, v_rec.rolname);
    END LOOP;
    EXECUTE pg_catalog.format(
        'GRANT CONNECT, TEMP ON DATABASE %I TO vera_test_admin, vera_test_noinherit_op, vera_app',
        v_db
    );
END
$$;

ALTER SCHEMA public OWNER TO vera_test_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM vera_admin;
GRANT USAGE, CREATE ON SCHEMA public TO vera_test_owner;

ALTER SCHEMA vera_security OWNER TO vera_test_owner;
REVOKE ALL ON SCHEMA vera_security FROM PUBLIC;
REVOKE ALL ON SCHEMA vera_security FROM vera_admin;
GRANT USAGE, CREATE ON SCHEMA vera_security TO vera_test_owner;

GRANT USAGE ON SCHEMA extensions TO vera_test_owner;

COMMIT;
