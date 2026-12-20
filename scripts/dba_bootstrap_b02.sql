-- VERA B02 Out-of-Band DBA Bootstrap Script (Dev & *_test Databases)
--
-- Execution authority: PostgreSQL cluster DBA (e.g., postgres), run once per target database.
-- Zero embedded or CLI-argument passwords: set distinct passwords interactively in psql via \password.
-- Least-privilege & strict dev/test separation:
--   * vera_admin is the development/non-test schema owner; its ONLY allowed member is vera_migrator
--     (WITH ADMIN FALSE, INHERIT TRUE, SET TRUE). Test roles NEVER receive membership in vera_admin.
--   * vera_operator is LOGIN NOINHERIT with ZERO vera_admin membership (narrow DML/function grants in 0002).
--   * No LOGIN role and neither vera_admin, vera_migrator, nor vera_operator can reach
--     vera_rls_reader (BYPASSRLS) or vera_security_owner directly or transitively.
--   * Zero REVOKE ... CASCADE is used; leaf-first revocations prevent unintended object drops.

BEGIN;

DO $$
DECLARE
    v_db text := pg_catalog.current_database();
    v_rec record;
    v_bad_members text[];
    v_bad_login text;
    v_schema_owner text;
BEGIN
    IF pg_catalog.current_setting('is_superuser') <> 'on' THEN
        RAISE EXCEPTION 'dba_bootstrap_b02.sql must be executed by a PostgreSQL SUPERUSER (current is_superuser=%)',
            pg_catalog.current_setting('is_superuser');
    END IF;

    -- 1. Non-login security and development schema-owner roles
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_admin') THEN
        CREATE ROLE vera_admin NOLOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_admin WITH NOLOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_security_owner') THEN
        CREATE ROLE vera_security_owner NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_security_owner WITH NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_rls_reader') THEN
        CREATE ROLE vera_rls_reader NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
    ELSE
        ALTER ROLE vera_rls_reader WITH NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
    END IF;

    -- 2. Operational login roles (passwords set interactively via psql \password, never here)
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_migrator') THEN
        CREATE ROLE vera_migrator LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_migrator WITH LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_operator') THEN
        CREATE ROLE vera_operator LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_operator WITH LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_app') THEN
        CREATE ROLE vera_app LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSE
        ALTER ROLE vera_app WITH LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;

    -- 3. Exclusive allowlist for vera_admin (vera_migrator ONLY) & anti-transitive closure
    -- Strip sub-memberships of operational/security roles leaves-first without CASCADE
    FOR v_rec IN
        WITH RECURSIVE sub_edges(group_oid, member_oid, depth) AS (
            SELECT am.roleid, am.member, 1
            FROM pg_catalog.pg_auth_members am
            JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
            WHERE r.rolname IN (
                'vera_migrator',
                'vera_operator',
                'vera_app',
                'vera_rls_reader',
                'vera_security_owner'
            )
            UNION
            SELECT am.roleid, am.member, se.depth + 1
            FROM sub_edges se
            JOIN pg_catalog.pg_auth_members am ON am.roleid = se.member_oid
        )
        SELECT DISTINCT r.rolname AS group_role, m.rolname AS member_role, se.depth
        FROM sub_edges se
        JOIN pg_catalog.pg_roles r ON r.oid = se.group_oid
        JOIN pg_catalog.pg_roles m ON m.oid = se.member_oid
        ORDER BY se.depth DESC, r.rolname, m.rolname
    LOOP
        EXECUTE pg_catalog.format('REVOKE %I FROM %I', v_rec.group_role, v_rec.member_role);
    END LOOP;

    -- Remove EVERY non-allowlisted member of vera_admin (including any test roles) without CASCADE
    FOR v_rec IN
        SELECT DISTINCT m.rolname AS member_role
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_admin'
          AND m.rolname <> 'vera_migrator'
    LOOP
        EXECUTE pg_catalog.format('REVOKE vera_admin FROM %I', v_rec.member_role);
    END LOOP;

    -- Normalize vera_migrator membership in vera_admin (ADMIN FALSE, INHERIT TRUE, SET TRUE)
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_admin'
          AND m.rolname = 'vera_migrator'
          AND am.admin_option IS TRUE
    ) THEN
        REVOKE ADMIN OPTION FOR vera_admin FROM vera_migrator;
    END IF;
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        JOIN pg_catalog.pg_roles m ON m.oid = am.member
        WHERE r.rolname = 'vera_admin'
          AND m.rolname = 'vera_migrator'
          AND (am.inherit_option IS FALSE OR am.set_option IS FALSE)
    ) THEN
        REVOKE vera_admin FROM vera_migrator;
    END IF;
    GRANT vera_admin TO vera_migrator WITH ADMIN FALSE, INHERIT TRUE, SET TRUE;

    -- Fail-closed recursive closure verification for vera_admin (vera_migrator ONLY)
    WITH RECURSIVE reach_admin(role_oid, member_oid) AS (
        SELECT am.roleid, am.member
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        WHERE r.rolname = 'vera_admin'
        UNION
        SELECT ra.role_oid, am.member
        FROM reach_admin ra
        JOIN pg_catalog.pg_auth_members am ON am.roleid = ra.member_oid
    )
    SELECT pg_catalog.array_agg(DISTINCT m.rolname ORDER BY m.rolname)
    INTO v_bad_members
    FROM reach_admin ra
    JOIN pg_catalog.pg_roles m ON m.oid = ra.member_oid
    WHERE m.rolname <> 'vera_migrator';

    IF v_bad_members IS NOT NULL THEN
        RAISE EXCEPTION 'Unauthorized direct or transitive vera_admin members remain: %', v_bad_members;
    END IF;

    -- Fail-closed recursive closure verification for vera_rls_reader and vera_security_owner
    WITH RECURSIVE reach_priv(role_oid, member_oid) AS (
        SELECT am.roleid, am.member
        FROM pg_catalog.pg_auth_members am
        JOIN pg_catalog.pg_roles r ON r.oid = am.roleid
        WHERE r.rolname IN ('vera_rls_reader', 'vera_security_owner')
        UNION
        SELECT rp.role_oid, am.member
        FROM reach_priv rp
        JOIN pg_catalog.pg_auth_members am ON am.roleid = rp.member_oid
    )
    SELECT pg_catalog.array_agg(DISTINCT m.rolname ORDER BY m.rolname)
    INTO v_bad_members
    FROM reach_priv rp
    JOIN pg_catalog.pg_roles m ON m.oid = rp.member_oid;

    IF v_bad_members IS NOT NULL THEN
        RAISE EXCEPTION 'Unauthorized members can reach vera_rls_reader or vera_security_owner: %', v_bad_members;
    END IF;

    SELECT rolname INTO v_bad_login
    FROM pg_catalog.pg_roles
    WHERE rolname IN ('vera_migrator', 'vera_operator', 'vera_app')
      AND (rolsuper IS TRUE OR rolbypassrls IS TRUE)
    LIMIT 1;

    IF v_bad_login IS NOT NULL THEN
        RAISE EXCEPTION 'Operational login role % must not hold SUPERUSER or BYPASSRLS', v_bad_login;
    END IF;

    -- 4. Database-level CONNECT isolation (current_database() only; PUBLIC revoked; non-allowlisted LOGIN revoked)
    EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM PUBLIC', v_db);
    EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM vera_admin, vera_security_owner, vera_rls_reader', v_db);

    IF v_db LIKE '%\_test' ESCAPE '\' THEN
        FOR v_rec IN
            SELECT rolname
            FROM pg_catalog.pg_roles
            WHERE rolcanlogin IS TRUE
              AND rolsuper IS FALSE
              AND rolname NOT IN ('vera_app', 'vera_test_admin', 'vera_test_noinherit_op')
        LOOP
            EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM %I', v_db, v_rec.rolname);
        END LOOP;
        EXECUTE pg_catalog.format('GRANT CONNECT, TEMP ON DATABASE %I TO vera_app', v_db);
    ELSE
        FOR v_rec IN
            SELECT rolname
            FROM pg_catalog.pg_roles
            WHERE rolcanlogin IS TRUE
              AND rolsuper IS FALSE
              AND rolname NOT IN ('vera_migrator', 'vera_operator', 'vera_app')
        LOOP
            EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM %I', v_db, v_rec.rolname);
        END LOOP;
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_owner') THEN
            EXECUTE pg_catalog.format('REVOKE ALL ON DATABASE %I FROM vera_test_owner', v_db);
        END IF;
        EXECUTE pg_catalog.format('GRANT CONNECT, TEMP ON DATABASE %I TO vera_migrator, vera_operator, vera_app', v_db);
    END IF;

    -- 5. Dedicated schemas and pgcrypto extension in current database
    CREATE SCHEMA IF NOT EXISTS extensions;
    REVOKE ALL ON SCHEMA extensions FROM PUBLIC;
    CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA extensions;

    -- Non-_test DBs always bind public & vera_security strictly to vera_admin.
    -- On *_test reruns after dba_bootstrap_test_roles_b02.sql, preserve vera_test_owner if present.
    IF v_db LIKE '%\_test' ESCAPE '\'
       AND EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_owner') THEN
        v_schema_owner := 'vera_test_owner';
    ELSE
        v_schema_owner := 'vera_admin';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = 'vera_security') THEN
        EXECUTE pg_catalog.format('CREATE SCHEMA vera_security AUTHORIZATION %I', v_schema_owner);
    ELSE
        EXECUTE pg_catalog.format('ALTER SCHEMA vera_security OWNER TO %I', v_schema_owner);
    END IF;
    REVOKE ALL ON SCHEMA vera_security FROM PUBLIC;

    EXECUTE pg_catalog.format('ALTER SCHEMA public OWNER TO %I', v_schema_owner);
    REVOKE ALL ON SCHEMA public FROM PUBLIC;

    IF v_schema_owner = 'vera_admin' THEN
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_owner') THEN
            REVOKE ALL ON SCHEMA public, vera_security, extensions FROM vera_test_owner;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_admin') THEN
            REVOKE ALL ON SCHEMA public, vera_security, extensions FROM vera_test_admin;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_noinherit_op') THEN
            REVOKE ALL ON SCHEMA public, vera_security, extensions FROM vera_test_noinherit_op;
        END IF;
        GRANT USAGE, CREATE ON SCHEMA public TO vera_admin;
        GRANT USAGE, CREATE ON SCHEMA vera_security TO vera_admin;
    ELSE
        REVOKE ALL ON SCHEMA public, vera_security FROM vera_admin;
        GRANT USAGE, CREATE ON SCHEMA public TO vera_test_owner;
        GRANT USAGE, CREATE ON SCHEMA vera_security TO vera_test_owner;
        GRANT USAGE ON SCHEMA extensions TO vera_test_owner;
    END IF;

    GRANT USAGE ON SCHEMA extensions TO vera_admin, vera_security_owner, vera_rls_reader, vera_operator, vera_app;
END
$$;

COMMIT;
