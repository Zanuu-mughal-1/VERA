-- VERA B02-T3 Out-of-Band DBA Security Functions Script
--
-- Execution authority: PostgreSQL cluster DBA (e.g., postgres), run AFTER 0001_initial_schema
-- tables exist and BEFORE 0002_security_rls_and_functions migration executes.
-- All SECURITY DEFINER functions declare fixed search_path excluding public, use 100%
-- schema-qualified names, revoke PUBLIC EXECUTE, and grant minimal explicit EXECUTE.

\set ON_ERROR_STOP on

BEGIN;

DO $$
BEGIN
    IF pg_catalog.current_setting('is_superuser') <> 'on' THEN
        RAISE EXCEPTION 'dba_security_functions_b02.sql must be executed by a PostgreSQL SUPERUSER';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_rls_reader' AND rolbypassrls IS TRUE AND rolcanlogin IS FALSE) THEN
        RAISE EXCEPTION 'Missing or invalid prerequisite role vera_rls_reader (expected NOLOGIN BYPASSRLS)';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_security_owner' AND rolbypassrls IS FALSE AND rolcanlogin IS FALSE) THEN
        RAISE EXCEPTION 'Missing or invalid prerequisite role vera_security_owner (expected NOLOGIN NOBYPASSRLS)';
    END IF;

    IF pg_catalog.to_regclass('public.workspace_memberships') IS NULL
       OR pg_catalog.to_regclass('vera_security.user_sessions') IS NULL THEN
        RAISE EXCEPTION 'Prerequisite 0001_initial_schema tables missing; run 0001 before dba_security_functions_b02.sql';
    END IF;
END
$$;

-- ===========================================================================
-- Group A: Owned by vera_rls_reader (NOLOGIN, BYPASSRLS, SELECT-only, zero DML)
-- ===========================================================================

CREATE OR REPLACE FUNCTION vera_security.is_active_workspace_member(p_workspace_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_uid uuid;
    v_ws_id uuid;
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN false;
    END IF;

    BEGIN
        v_uid := NULLIF(pg_catalog.current_setting('app.current_user_id', true), '')::uuid;
        v_ws_id := NULLIF(pg_catalog.current_setting('app.current_workspace_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RETURN false;
    END;

    IF v_uid IS NULL OR v_ws_id IS NULL OR v_ws_id IS DISTINCT FROM p_workspace_id THEN
        RETURN false;
    END IF;

    RETURN EXISTS (
        SELECT 1
        FROM public.workspace_memberships wm
        JOIN public.users u ON u.id = wm.user_id
        WHERE wm.workspace_id = p_workspace_id
          AND wm.user_id = v_uid
          AND wm.is_active IS TRUE
          AND u.is_active IS TRUE
    );
END
$$;

CREATE OR REPLACE FUNCTION vera_security.is_job_accessible(p_workspace_id uuid, p_job_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_uid uuid;
    v_is_restricted boolean;
BEGIN
    IF p_workspace_id IS NULL OR p_job_id IS NULL THEN
        RETURN false;
    END IF;

    IF NOT vera_security.is_active_workspace_member(p_workspace_id) THEN
        RETURN false;
    END IF;

    BEGIN
        v_uid := NULLIF(pg_catalog.current_setting('app.current_user_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RETURN false;
    END;

    SELECT j.is_restricted
    INTO v_is_restricted
    FROM public.jobs j
    WHERE j.workspace_id = p_workspace_id
      AND j.id = p_job_id;

    IF NOT FOUND THEN
        RETURN false;
    END IF;

    IF v_is_restricted IS FALSE THEN
        RETURN true;
    END IF;

    -- Restricted jobs (jobs.is_restricted DEFAULT true) require an explicit job_grants row,
    -- even for workspace admins or owners.
    RETURN EXISTS (
        SELECT 1
        FROM public.job_grants g
        WHERE g.workspace_id = p_workspace_id
          AND g.job_id = p_job_id
          AND g.user_id = v_uid
    );
END
$$;

CREATE OR REPLACE FUNCTION vera_security.is_run_accessible(p_workspace_id uuid, p_run_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_job_id uuid;
BEGIN
    IF p_workspace_id IS NULL OR p_run_id IS NULL THEN
        RETURN false;
    END IF;

    SELECT er.job_id
    INTO v_job_id
    FROM public.evaluation_runs er
    WHERE er.workspace_id = p_workspace_id
      AND er.id = p_run_id;

    IF NOT FOUND THEN
        RETURN false;
    END IF;

    RETURN vera_security.is_job_accessible(p_workspace_id, v_job_id);
END
$$;

CREATE OR REPLACE FUNCTION vera_security.is_run_candidate_accessible(p_workspace_id uuid, p_run_candidate_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_run_id uuid;
BEGIN
    IF p_workspace_id IS NULL OR p_run_candidate_id IS NULL THEN
        RETURN false;
    END IF;

    SELECT rc.run_id
    INTO v_run_id
    FROM public.run_candidates rc
    WHERE rc.workspace_id = p_workspace_id
      AND rc.id = p_run_candidate_id;

    IF NOT FOUND THEN
        RETURN false;
    END IF;

    RETURN vera_security.is_run_accessible(p_workspace_id, v_run_id);
END
$$;

CREATE OR REPLACE FUNCTION vera_security.list_user_workspaces()
RETURNS TABLE(
    workspace_id uuid,
    slug text,
    name text,
    role text,
    permission_revision bigint
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_uid uuid;
BEGIN
    BEGIN
        v_uid := NULLIF(pg_catalog.current_setting('app.current_user_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RETURN;
    END;

    IF v_uid IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT w.id, w.slug::text, w.name::text, wm.role::text, w.permission_revision
    FROM public.workspace_memberships wm
    JOIN public.workspaces w ON w.id = wm.workspace_id
    JOIN public.users u ON u.id = wm.user_id
    WHERE wm.user_id = v_uid
      AND wm.is_active IS TRUE
      AND u.is_active IS TRUE
    ORDER BY w.created_at, w.slug;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.list_workspace_members(p_workspace_id uuid)
RETURNS TABLE(
    user_id uuid,
    email text,
    role text,
    is_active boolean
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
#variable_conflict use_column
BEGIN
    IF NOT vera_security.is_active_workspace_member(p_workspace_id) THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT wm.user_id, u.email::text, wm.role::text, wm.is_active
    FROM public.workspace_memberships wm
    JOIN public.users u ON u.id = wm.user_id
    WHERE wm.workspace_id = p_workspace_id
    ORDER BY u.email;
END
$$;

-- Internal helpers owned by vera_rls_reader, executable ONLY by vera_security_owner

CREATE OR REPLACE FUNCTION vera_security.is_user_workspace_member(p_workspace_id uuid, p_user_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
BEGIN
    IF p_workspace_id IS NULL OR p_user_id IS NULL THEN
        RETURN false;
    END IF;

    RETURN EXISTS (
        SELECT 1
        FROM public.workspace_memberships wm
        JOIN public.users u ON u.id = wm.user_id
        WHERE wm.workspace_id = p_workspace_id
          AND wm.user_id = p_user_id
          AND wm.is_active IS TRUE
          AND u.is_active IS TRUE
    );
END
$$;

CREATE OR REPLACE FUNCTION vera_security.count_workspace_owners(p_workspace_id uuid)
RETURNS integer
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_cnt integer;
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN 0;
    END IF;

    SELECT pg_catalog.count(*)::integer
    INTO v_cnt
    FROM public.workspace_memberships wm
    WHERE wm.workspace_id = p_workspace_id
      AND wm.role = 'owner'
      AND wm.is_active IS TRUE;

    RETURN COALESCE(v_cnt, 0);
END
$$;

CREATE OR REPLACE FUNCTION vera_security.workspace_exists(p_workspace_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN false;
    END IF;

    RETURN EXISTS (
        SELECT 1 FROM public.workspaces w WHERE w.id = p_workspace_id
    );
END
$$;

CREATE OR REPLACE FUNCTION vera_security.first_active_workspace(p_user_id uuid)
RETURNS uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_ws_id uuid;
BEGIN
    IF p_user_id IS NULL THEN
        RETURN NULL;
    END IF;

    SELECT wm.workspace_id
    INTO v_ws_id
    FROM public.workspace_memberships wm
    JOIN public.users u ON u.id = wm.user_id
    WHERE wm.user_id = p_user_id
      AND wm.is_active IS TRUE
      AND u.is_active IS TRUE
    ORDER BY wm.created_at, wm.workspace_id
    LIMIT 1;

    RETURN v_ws_id;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.get_user_workspace_role(p_workspace_id uuid, p_user_id uuid)
RETURNS text
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_role text;
BEGIN
    IF p_workspace_id IS NULL OR p_user_id IS NULL THEN
        RETURN NULL;
    END IF;

    SELECT wm.role::text
    INTO v_role
    FROM public.workspace_memberships wm
    JOIN public.users u ON u.id = wm.user_id
    WHERE wm.workspace_id = p_workspace_id
      AND wm.user_id = p_user_id
      AND wm.is_active IS TRUE
      AND u.is_active IS TRUE;

    RETURN v_role;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.list_user_membership_workspace_ids(p_user_id uuid)
RETURNS SETOF uuid
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
BEGIN
    IF p_user_id IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT DISTINCT wm.workspace_id
    FROM public.workspace_memberships wm
    WHERE wm.user_id = p_user_id;
END
$$;

ALTER FUNCTION vera_security.is_active_workspace_member(uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.is_job_accessible(uuid, uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.is_run_accessible(uuid, uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.is_run_candidate_accessible(uuid, uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.list_user_workspaces() OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.list_workspace_members(uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.is_user_workspace_member(uuid, uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.count_workspace_owners(uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.workspace_exists(uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.first_active_workspace(uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.get_user_workspace_role(uuid, uuid) OWNER TO vera_rls_reader;
ALTER FUNCTION vera_security.list_user_membership_workspace_ids(uuid) OWNER TO vera_rls_reader;

REVOKE ALL ON FUNCTION vera_security.is_active_workspace_member(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.is_job_accessible(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.is_run_accessible(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.is_run_candidate_accessible(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.list_user_workspaces() FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.list_workspace_members(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.is_user_workspace_member(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.count_workspace_owners(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.workspace_exists(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.first_active_workspace(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.get_user_workspace_role(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.list_user_membership_workspace_ids(uuid) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION vera_security.is_active_workspace_member(uuid) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.is_job_accessible(uuid, uuid) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.is_run_accessible(uuid, uuid) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.is_run_candidate_accessible(uuid, uuid) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.list_user_workspaces() TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.list_workspace_members(uuid) TO vera_app;

GRANT EXECUTE ON FUNCTION vera_security.is_user_workspace_member(uuid, uuid) TO vera_security_owner;
GRANT EXECUTE ON FUNCTION vera_security.count_workspace_owners(uuid) TO vera_security_owner;
GRANT EXECUTE ON FUNCTION vera_security.workspace_exists(uuid) TO vera_security_owner;
GRANT EXECUTE ON FUNCTION vera_security.first_active_workspace(uuid) TO vera_security_owner;
GRANT EXECUTE ON FUNCTION vera_security.get_user_workspace_role(uuid, uuid) TO vera_security_owner;
GRANT EXECUTE ON FUNCTION vera_security.list_user_membership_workspace_ids(uuid) TO vera_security_owner;

-- ===========================================================================
-- Group B: Owned by vera_security_owner (NOLOGIN, NOBYPASSRLS)
-- ===========================================================================

CREATE OR REPLACE FUNCTION vera_security.auth_authenticate_and_issue_session(
    p_email text,
    p_password text,
    p_token_hash text,
    p_csrf_token text,
    p_ip_hmac text,
    p_acct_hmac text,
    p_max_failures integer DEFAULT 5,
    p_lockout_seconds integer DEFAULT 900
)
RETURNS TABLE(
    outcome text,
    user_id uuid,
    active_workspace_id uuid,
    retry_after_seconds integer
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_now timestamptz := pg_catalog.clock_timestamp();
    v_locked_until timestamptz;
    v_user record;
    v_valid boolean := false;
    v_ws_id uuid;
    v_dummy_hash text := '$2b$04$000000000000000000000u0000000000000000000000000000000';
    v_new_fail_ip integer;
    v_new_fail_acct integer;
BEGIN
    IF p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid session token hash format';
    END IF;

    SELECT pg_catalog.max(a.locked_until)
    INTO v_locked_until
    FROM vera_security.auth_login_attempts a
    WHERE ((a.scope = 'ip' AND a.bucket_key_hmac = p_ip_hmac)
        OR (a.scope = 'account' AND a.bucket_key_hmac = p_acct_hmac))
      AND a.locked_until > v_now;

    IF v_locked_until IS NOT NULL THEN
        RETURN QUERY SELECT
            'locked'::text,
            NULL::uuid,
            NULL::uuid,
            GREATEST(1, pg_catalog.ceil(EXTRACT(epoch FROM (v_locked_until - v_now)))::integer);
        RETURN;
    END IF;

    SELECT u.id, u.password_hash, u.is_active
    INTO v_user
    FROM public.users u
    WHERE pg_catalog.lower(u.email) = pg_catalog.lower(pg_catalog.btrim(p_email));

    IF FOUND AND v_user.is_active IS TRUE AND p_password IS NOT NULL THEN
        v_valid := (extensions.crypt(p_password, v_user.password_hash) = v_user.password_hash);
    ELSE
        PERFORM extensions.crypt(COALESCE(p_password, ''), v_dummy_hash);
        v_valid := false;
    END IF;

    IF NOT v_valid THEN
        INSERT INTO vera_security.auth_login_attempts (bucket_key_hmac, scope, failed_count, first_failed_at, locked_until, updated_at)
        VALUES (
            p_ip_hmac,
            'ip',
            1,
            v_now,
            CASE WHEN 1 >= p_max_failures THEN v_now + pg_catalog.make_interval(secs => p_lockout_seconds) ELSE NULL END,
            v_now
        )
        ON CONFLICT (bucket_key_hmac, scope) DO UPDATE
        SET failed_count = vera_security.auth_login_attempts.failed_count + 1,
            locked_until = CASE
                WHEN vera_security.auth_login_attempts.failed_count + 1 >= p_max_failures
                THEN v_now + pg_catalog.make_interval(secs => p_lockout_seconds)
                ELSE vera_security.auth_login_attempts.locked_until
            END,
            updated_at = v_now
        RETURNING failed_count INTO v_new_fail_ip;

        INSERT INTO vera_security.auth_login_attempts (bucket_key_hmac, scope, failed_count, first_failed_at, locked_until, updated_at)
        VALUES (
            p_acct_hmac,
            'account',
            1,
            v_now,
            CASE WHEN 1 >= p_max_failures THEN v_now + pg_catalog.make_interval(secs => p_lockout_seconds) ELSE NULL END,
            v_now
        )
        ON CONFLICT (bucket_key_hmac, scope) DO UPDATE
        SET failed_count = vera_security.auth_login_attempts.failed_count + 1,
            locked_until = CASE
                WHEN vera_security.auth_login_attempts.failed_count + 1 >= p_max_failures
                THEN v_now + pg_catalog.make_interval(secs => p_lockout_seconds)
                ELSE vera_security.auth_login_attempts.locked_until
            END,
            updated_at = v_now
        RETURNING failed_count INTO v_new_fail_acct;

        IF v_new_fail_ip >= p_max_failures OR v_new_fail_acct >= p_max_failures THEN
            RETURN QUERY SELECT 'locked'::text, NULL::uuid, NULL::uuid, p_lockout_seconds;
        ELSE
            RETURN QUERY SELECT 'invalid_credentials'::text, NULL::uuid, NULL::uuid, 0;
        END IF;
        RETURN;
    END IF;

    DELETE FROM vera_security.auth_login_attempts a
    WHERE a.scope = 'account' AND a.bucket_key_hmac = p_acct_hmac;

    v_ws_id := vera_security.first_active_workspace(v_user.id);

    INSERT INTO vera_security.user_sessions (
        user_id,
        active_workspace_id,
        session_token_hash,
        csrf_token
    )
    VALUES (
        v_user.id,
        v_ws_id,
        p_token_hash,
        p_csrf_token
    );

    RETURN QUERY SELECT 'ok'::text, v_user.id, v_ws_id, 0;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.auth_lookup_session(p_token_hash text)
RETURNS TABLE(
    user_id uuid,
    active_workspace_id uuid,
    csrf_token text,
    expires_at timestamptz
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_rec record;
    v_valid_ws uuid;
BEGIN
    IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
        RETURN;
    END IF;

    SELECT s.id, s.user_id, s.active_workspace_id, s.csrf_token, s.expires_at
    INTO v_rec
    FROM vera_security.user_sessions s
    JOIN public.users u ON u.id = s.user_id
    WHERE s.session_token_hash = p_token_hash
      AND s.revoked_at IS NULL
      AND s.expires_at > pg_catalog.now()
      AND u.is_active IS TRUE;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    IF v_rec.active_workspace_id IS NOT NULL
       AND vera_security.is_user_workspace_member(v_rec.active_workspace_id, v_rec.user_id) THEN
        v_valid_ws := v_rec.active_workspace_id;
    ELSE
        v_valid_ws := NULL;
    END IF;

    UPDATE vera_security.user_sessions s
    SET active_workspace_id = v_valid_ws,
        last_seen_at = pg_catalog.now()
    WHERE s.id = v_rec.id;

    RETURN QUERY SELECT v_rec.user_id, v_valid_ws, v_rec.csrf_token::text, v_rec.expires_at;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.auth_set_active_workspace(p_token_hash text, p_workspace_id uuid)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_session record;
BEGIN
    IF p_token_hash IS NULL OR p_workspace_id IS NULL THEN
        RETURN false;
    END IF;

    SELECT s.id, s.user_id
    INTO v_session
    FROM vera_security.user_sessions s
    JOIN public.users u ON u.id = s.user_id
    WHERE s.session_token_hash = p_token_hash
      AND s.revoked_at IS NULL
      AND s.expires_at > pg_catalog.now()
      AND u.is_active IS TRUE;

    IF NOT FOUND THEN
        RETURN false;
    END IF;

    IF NOT vera_security.is_user_workspace_member(p_workspace_id, v_session.user_id) THEN
        RETURN false;
    END IF;

    UPDATE vera_security.user_sessions s
    SET active_workspace_id = p_workspace_id,
        last_seen_at = pg_catalog.now()
    WHERE s.id = v_session.id;

    RETURN true;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.auth_revoke_session(p_token_hash text, p_csrf_token text DEFAULT NULL)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
BEGIN
    IF p_token_hash IS NULL THEN
        RETURN false;
    END IF;

    UPDATE vera_security.user_sessions s
    SET revoked_at = pg_catalog.now()
    WHERE s.session_token_hash = p_token_hash
      AND s.revoked_at IS NULL
      AND (p_csrf_token IS NULL OR s.csrf_token = p_csrf_token);

    RETURN FOUND;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.auth_revoke_all_user_sessions(p_user_id uuid)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_cnt integer;
BEGIN
    IF p_user_id IS NULL THEN
        RETURN 0;
    END IF;

    UPDATE vera_security.user_sessions s
    SET revoked_at = pg_catalog.now()
    WHERE s.user_id = p_user_id
      AND s.revoked_at IS NULL;

    GET DIAGNOSTICS v_cnt = ROW_COUNT;
    RETURN v_cnt;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.auth_prune_expired(p_session_days integer DEFAULT 30, p_attempt_days integer DEFAULT 7)
RETURNS TABLE(deleted_sessions integer, deleted_attempts integer)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_del_sessions integer;
    v_del_attempts integer;
BEGIN
    IF p_session_days < 1 OR p_attempt_days < 1 THEN
        RAISE EXCEPTION 'Retention thresholds must be >= 1 day';
    END IF;

    DELETE FROM vera_security.user_sessions s
    WHERE (s.revoked_at IS NOT NULL AND s.revoked_at < pg_catalog.now() - pg_catalog.make_interval(days => p_session_days))
       OR s.expires_at < pg_catalog.now() - pg_catalog.make_interval(days => p_session_days);
    GET DIAGNOSTICS v_del_sessions = ROW_COUNT;

    DELETE FROM vera_security.auth_login_attempts a
    WHERE a.updated_at < pg_catalog.now() - pg_catalog.make_interval(days => p_attempt_days);
    GET DIAGNOSTICS v_del_attempts = ROW_COUNT;

    RETURN QUERY SELECT v_del_sessions, v_del_attempts;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.trg_02_membership_hierarchy_and_cleanup()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_expected_owner text := CASE WHEN pg_catalog.current_database() ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
    v_is_operator boolean := (session_user = 'vera_operator');
    v_is_owner_with_usage boolean := pg_catalog.pg_has_role(session_user, v_expected_owner, 'USAGE');
    v_ws_id uuid := CASE WHEN TG_OP = 'DELETE' THEN OLD.workspace_id ELSE NEW.workspace_id END;
    v_target_uid uuid := CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END;
    v_actor_id uuid;
    v_actor_role text;
    v_actor_rank integer;
    v_old_rank integer;
    v_new_rank integer;
BEGIN
    -- Inside SECURITY DEFINER (owned by vera_security_owner), current_user is the function owner,
    -- never the caller. Rely on unforgeable session_user (paired with SECURITY INVOKER trg_01)
    -- and reject SET ROLE escalation when session_user holds SET without inherited USAGE.
    IF pg_catalog.pg_has_role(session_user, v_expected_owner, 'SET')
       AND NOT pg_catalog.pg_has_role(session_user, v_expected_owner, 'USAGE') THEN
        RAISE EXCEPTION 'Session user % lacks inherited USAGE privilege on %', session_user, v_expected_owner;
    END IF;

    -- Runtime caller hierarchy enforcement (skipped only for verified operator or owner with USAGE)
    IF NOT (v_is_operator OR v_is_owner_with_usage) THEN
        IF (TG_OP IN ('INSERT', 'UPDATE') AND NEW.role = 'owner')
           OR (TG_OP IN ('UPDATE', 'DELETE') AND OLD.role = 'owner') THEN
            RAISE EXCEPTION 'Runtime role % cannot create, modify, or delete owner memberships', session_user;
        END IF;

        BEGIN
            v_actor_id := NULLIF(pg_catalog.current_setting('app.current_user_id', true), '')::uuid;
        EXCEPTION WHEN invalid_text_representation THEN
            v_actor_id := NULL;
        END;

        IF v_actor_id IS NULL THEN
            RAISE EXCEPTION 'Missing valid app.current_user_id for membership mutation';
        END IF;

        IF v_actor_id = v_target_uid THEN
            RAISE EXCEPTION 'Users cannot modify their own workspace membership';
        END IF;

        v_actor_role := vera_security.get_user_workspace_role(v_ws_id, v_actor_id);
        v_actor_rank := CASE v_actor_role
            WHEN 'owner' THEN 4
            WHEN 'admin' THEN 3
            WHEN 'recruiter' THEN 2
            WHEN 'hiring_manager' THEN 2
            WHEN 'interviewer' THEN 1
            WHEN 'viewer' THEN 1
            ELSE 0
        END;

        IF v_actor_rank = 0 THEN
            RAISE EXCEPTION 'Actor % holds no active role in workspace %', v_actor_id, v_ws_id;
        END IF;

        IF TG_OP IN ('UPDATE', 'DELETE') THEN
            v_old_rank := CASE OLD.role
                WHEN 'owner' THEN 4
                WHEN 'admin' THEN 3
                WHEN 'recruiter' THEN 2
                WHEN 'hiring_manager' THEN 2
                WHEN 'interviewer' THEN 1
                WHEN 'viewer' THEN 1
                ELSE 0
            END;
            IF v_actor_rank <= v_old_rank THEN
                RAISE EXCEPTION 'Insufficient role rank (%) to modify existing role (%)', v_actor_rank, OLD.role;
            END IF;
        END IF;

        IF TG_OP IN ('INSERT', 'UPDATE') THEN
            v_new_rank := CASE NEW.role
                WHEN 'owner' THEN 4
                WHEN 'admin' THEN 3
                WHEN 'recruiter' THEN 2
                WHEN 'hiring_manager' THEN 2
                WHEN 'interviewer' THEN 1
                WHEN 'viewer' THEN 1
                ELSE 0
            END;
            IF v_actor_rank <= v_new_rank THEN
                RAISE EXCEPTION 'Insufficient role rank (%) to assign target role (%)', v_actor_rank, NEW.role;
            END IF;
        END IF;
    END IF;

    -- Unconditional last-owner protection (applies to ALL roles unless parent workspace was deleted)
    IF (TG_OP = 'DELETE' AND OLD.role = 'owner' AND OLD.is_active IS TRUE)
       OR (TG_OP = 'UPDATE' AND OLD.role = 'owner' AND OLD.is_active IS TRUE
           AND (NEW.role <> 'owner' OR NEW.is_active IS FALSE OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id)) THEN
        PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('ws_owner:' || OLD.workspace_id::text));
        IF vera_security.workspace_exists(OLD.workspace_id)
           AND vera_security.count_workspace_owners(OLD.workspace_id) <= 1 THEN
            RAISE EXCEPTION 'Cannot remove, demote, or deactivate the last active owner of workspace %', OLD.workspace_id;
        END IF;
    END IF;

    -- Clean up active_workspace_id in user_sessions BEFORE fk_user_sessions_active_membership (ON DELETE RESTRICT)
    IF TG_OP = 'DELETE' THEN
        UPDATE vera_security.user_sessions s
        SET active_workspace_id = NULL
        WHERE s.user_id = OLD.user_id
          AND s.active_workspace_id = OLD.workspace_id;
        RETURN OLD;
    END IF;

    IF TG_OP = 'UPDATE' AND (NEW.is_active IS FALSE OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id) THEN
        UPDATE vera_security.user_sessions s
        SET active_workspace_id = NULL
        WHERE s.user_id = OLD.user_id
          AND s.active_workspace_id = OLD.workspace_id;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        NEW.updated_at := pg_catalog.now();
    END IF;

    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.trg_bump_permission_revision()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions, pg_temp
AS $$
DECLARE
    v_ws_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'users' THEN
        IF OLD.is_active IS DISTINCT FROM NEW.is_active THEN
            UPDATE public.workspaces w
            SET permission_revision = w.permission_revision + 1,
                updated_at = pg_catalog.now()
            WHERE w.id IN (
                SELECT vera_security.list_user_membership_workspace_ids(NEW.id)
            );
        END IF;
        RETURN NULL;
    END IF;

    IF TG_TABLE_NAME = 'jobs' THEN
        IF OLD.is_restricted IS DISTINCT FROM NEW.is_restricted THEN
            UPDATE public.workspaces w
            SET permission_revision = w.permission_revision + 1,
                updated_at = pg_catalog.now()
            WHERE w.id = NEW.workspace_id;
        END IF;
        RETURN NULL;
    END IF;

    -- workspace_memberships & job_grants
    v_ws_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.workspace_id ELSE NEW.workspace_id END;
    UPDATE public.workspaces w
    SET permission_revision = w.permission_revision + 1,
        updated_at = pg_catalog.now()
    WHERE w.id = v_ws_id;

    RETURN NULL;
END
$$;

ALTER FUNCTION vera_security.auth_authenticate_and_issue_session(text, text, text, text, text, text, integer, integer) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.auth_lookup_session(text) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.auth_set_active_workspace(text, uuid) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.auth_revoke_session(text, text) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.auth_revoke_all_user_sessions(uuid) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.auth_prune_expired(integer, integer) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.trg_02_membership_hierarchy_and_cleanup() OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.trg_bump_permission_revision() OWNER TO vera_security_owner;

REVOKE ALL ON FUNCTION vera_security.auth_authenticate_and_issue_session(text, text, text, text, text, text, integer, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.auth_lookup_session(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.auth_set_active_workspace(text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.auth_revoke_session(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.auth_revoke_all_user_sessions(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.auth_prune_expired(integer, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.trg_02_membership_hierarchy_and_cleanup() FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.trg_bump_permission_revision() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION vera_security.auth_authenticate_and_issue_session(text, text, text, text, text, text, integer, integer) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.auth_lookup_session(text) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.auth_set_active_workspace(text, uuid) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.auth_revoke_session(text, text) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.auth_revoke_all_user_sessions(uuid) TO vera_operator, vera_app;
GRANT EXECUTE ON FUNCTION vera_security.auth_prune_expired(integer, integer) TO vera_operator;

DO $$
DECLARE
    v_owner_role text := CASE WHEN pg_catalog.current_database() ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
BEGIN
    IF v_owner_role = 'vera_test_owner' AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'vera_test_owner') THEN
        RAISE EXCEPTION 'Missing prerequisite test schema owner vera_test_owner on *_test database';
    END IF;

    EXECUTE pg_catalog.format('GRANT EXECUTE ON FUNCTION vera_security.auth_revoke_all_user_sessions(uuid) TO %I', v_owner_role);
    EXECUTE pg_catalog.format('GRANT EXECUTE ON FUNCTION vera_security.auth_prune_expired(integer, integer) TO %I', v_owner_role);
    EXECUTE pg_catalog.format('GRANT EXECUTE ON FUNCTION vera_security.trg_02_membership_hierarchy_and_cleanup() TO %I', v_owner_role);
    EXECUTE pg_catalog.format('GRANT EXECUTE ON FUNCTION vera_security.trg_bump_permission_revision() TO %I', v_owner_role);
END
$$;

DO $$
DECLARE
    v_fn_count integer;
    v_bad_fn text;
BEGIN
    SELECT pg_catalog.count(DISTINCT p.proname)::integer
    INTO v_fn_count
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'vera_security'
      AND p.proname IN (
          'is_active_workspace_member', 'is_job_accessible', 'is_run_accessible', 'is_run_candidate_accessible',
          'list_user_workspaces', 'list_workspace_members',
          'is_user_workspace_member', 'count_workspace_owners', 'workspace_exists',
          'first_active_workspace', 'get_user_workspace_role', 'list_user_membership_workspace_ids',
          'auth_authenticate_and_issue_session', 'auth_lookup_session', 'auth_set_active_workspace',
          'auth_revoke_session', 'auth_revoke_all_user_sessions', 'auth_prune_expired',
          'trg_02_membership_hierarchy_and_cleanup', 'trg_bump_permission_revision'
      );

    IF v_fn_count <> 20 THEN
        RAISE EXCEPTION 'dba_security_functions_b02.sql post-check failed: expected 20 functions in vera_security, found %', v_fn_count;
    END IF;

    SELECT p.proname
    INTO v_bad_fn
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'vera_security'
      AND p.proname IN (
          'is_active_workspace_member', 'is_job_accessible', 'is_run_accessible', 'is_run_candidate_accessible',
          'list_user_workspaces', 'list_workspace_members',
          'is_user_workspace_member', 'count_workspace_owners', 'workspace_exists',
          'first_active_workspace', 'get_user_workspace_role', 'list_user_membership_workspace_ids',
          'auth_authenticate_and_issue_session', 'auth_lookup_session', 'auth_set_active_workspace',
          'auth_revoke_session', 'auth_revoke_all_user_sessions', 'auth_prune_expired',
          'trg_02_membership_hierarchy_and_cleanup', 'trg_bump_permission_revision'
      )
      AND (
          p.prosecdef IS NOT TRUE
          OR EXISTS (
              SELECT 1
              FROM pg_catalog.aclexplode(COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))) AS acl
              WHERE acl.grantee = 0
                AND acl.privilege_type = 'EXECUTE'
          )
          OR NOT EXISTS (
              SELECT 1
              FROM pg_catalog.unnest(COALESCE(p.proconfig, ARRAY[]::text[])) cfg
              WHERE cfg = 'search_path=pg_catalog, vera_security, extensions, pg_temp'
          )
          OR (
              p.proname IN (
                  'is_active_workspace_member', 'is_job_accessible', 'is_run_accessible', 'is_run_candidate_accessible',
                  'list_user_workspaces', 'list_workspace_members',
                  'is_user_workspace_member', 'count_workspace_owners', 'workspace_exists',
                  'first_active_workspace', 'get_user_workspace_role', 'list_user_membership_workspace_ids'
              )
              AND pg_catalog.pg_get_userbyid(p.proowner) IS DISTINCT FROM 'vera_rls_reader'
          )
          OR (
              p.proname IN (
                  'auth_authenticate_and_issue_session', 'auth_lookup_session', 'auth_set_active_workspace',
                  'auth_revoke_session', 'auth_revoke_all_user_sessions', 'auth_prune_expired',
                  'trg_02_membership_hierarchy_and_cleanup', 'trg_bump_permission_revision'
              )
              AND pg_catalog.pg_get_userbyid(p.proowner) IS DISTINCT FROM 'vera_security_owner'
          )
      )
    LIMIT 1;

    IF v_bad_fn IS NOT NULL THEN
        RAISE EXCEPTION 'dba_security_functions_b02.sql post-check failed for function %', v_bad_fn;
    END IF;
END
$$;

COMMIT;
