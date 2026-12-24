-- Basic VERA user registration only. No workspace or invitation routines are installed here.
-- Run with psql -v ON_ERROR_STOP=1 as a trusted DBA, on a verified local _test database.
BEGIN;

DO $$
DECLARE
    v_security_owner pg_catalog.pg_roles%ROWTYPE;
    v_installer_superuser boolean;
BEGIN
    IF pg_catalog.current_database() <> 'vera_signup_test'
       AND pg_catalog.current_setting('vera.registration_allow_db', true) IS DISTINCT FROM pg_catalog.current_database() THEN
        RAISE EXCEPTION 'Refusing basic registration installation outside vera_signup_test unless vera.registration_allow_db matches current_database()';
    END IF;
    SELECT * INTO v_security_owner FROM pg_catalog.pg_roles WHERE rolname = 'vera_security_owner';
    IF NOT FOUND OR v_security_owner.rolsuper OR v_security_owner.rolbypassrls OR v_security_owner.rolcreatedb
       OR v_security_owner.rolcreaterole OR v_security_owner.rolcanlogin THEN
        RAISE EXCEPTION 'vera_security_owner is missing or has unsafe role attributes';
    END IF;
    SELECT rolsuper INTO v_installer_superuser
    FROM pg_catalog.pg_roles WHERE rolname = current_user;
    IF NOT COALESCE(v_installer_superuser, false) THEN
        RAISE EXCEPTION 'Basic registration installer must run as a PostgreSQL superuser to set the exact routine owner and grants';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.alembic_version
                   WHERE version_num IN (
                       '0002a_rls_reader_users_columns',
                       '0003_b03_data_foundation',
                       '0004_b04_retrieval',
                       '0005_b04_relationship_integrity'
                   ))
       OR NOT EXISTS (SELECT 1 FROM public.vera_registration_alembic_version
                      WHERE version_num = 'reg_0001_basic_registration')
       OR pg_catalog.to_regclass('vera_security.basic_registration_rate_buckets') IS NULL THEN
        RAISE EXCEPTION 'Expected supported core revision (0002a through 0005) and registration-only revision reg_0001_basic_registration';
    END IF;
    IF NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.users', 'email', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.users', 'password_hash', 'INSERT')
       OR NOT pg_catalog.has_table_privilege('vera_security_owner', 'vera_security.user_sessions', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'workspace_id', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'actor_user_id', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'action', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'resource_type', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'resource_id', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'trace_id', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'public.audit_logs', 'metadata_json', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'scope', 'SELECT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'bucket_hmac', 'SELECT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'scope', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'bucket_hmac', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'attempt_count', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'window_started_at', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'updated_at', 'INSERT')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'attempt_count', 'UPDATE')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'window_started_at', 'UPDATE')
       OR NOT pg_catalog.has_column_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'updated_at', 'UPDATE')
       OR NOT pg_catalog.has_table_privilege('vera_security_owner', 'vera_security.basic_registration_rate_buckets', 'DELETE') THEN
        RAISE EXCEPTION 'Required narrow vera_security_owner registration/rate-limit privileges are missing';
    END IF;
    IF NOT pg_catalog.has_function_privilege('vera_app', 'extensions.crypt(text,text)', 'EXECUTE')
       OR NOT pg_catalog.has_function_privilege('vera_app', 'extensions.gen_salt(text,integer)', 'EXECUTE') THEN
        RAISE EXCEPTION 'Existing exact pgcrypto password-helper EXECUTE grants are required';
    END IF;
END $$;

-- Signup has no active workspace. Avoid invoking a workspace helper owned
-- by a different role, and allow only the new user's own audit event.
ALTER POLICY audit_basic_registration_owner_insert ON public.audit_logs
    WITH CHECK (workspace_id IS NULL AND action = 'account.registered'
                AND resource_type = 'user' AND resource_id = actor_user_id::text);

CREATE OR REPLACE FUNCTION vera_security.basic_registration_consume_rate_limit(
    p_ip_hmac text, p_email_hmac text
)
RETURNS TABLE(allowed boolean, retry_after_seconds integer)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions
AS $$
DECLARE
    v_now timestamptz := pg_catalog.clock_timestamp();
    v_scope text;
    v_key text;
    v_limit integer;
    v_count integer;
    v_started timestamptz;
    v_allowed boolean := true;
    v_retry integer := 0;
BEGIN
    IF p_ip_hmac IS NULL OR p_email_hmac IS NULL
       OR p_ip_hmac !~ '^[0-9a-f]{64}$' OR p_email_hmac !~ '^[0-9a-f]{64}$' THEN
        RETURN QUERY SELECT false, 3600;
        RETURN;
    END IF;
    WITH stale AS (
        SELECT b.id FROM vera_security.basic_registration_rate_buckets b
        WHERE b.window_started_at < v_now - interval '7 days'
        ORDER BY b.window_started_at LIMIT 500 FOR UPDATE SKIP LOCKED
    )
    DELETE FROM vera_security.basic_registration_rate_buckets b USING stale s WHERE b.id = s.id;

    FOR v_scope, v_key, v_limit IN
        SELECT q.scope, q.bucket_hmac, q.max_attempts
        FROM (VALUES ('ip'::text, p_ip_hmac, 10), ('email'::text, p_email_hmac, 3))
             AS q(scope, bucket_hmac, max_attempts)
        ORDER BY q.scope, q.bucket_hmac
    LOOP
        INSERT INTO vera_security.basic_registration_rate_buckets AS current_bucket
            (scope, bucket_hmac, attempt_count, window_started_at, updated_at)
        VALUES (v_scope, v_key, 1, v_now, v_now)
        ON CONFLICT (scope, bucket_hmac) DO UPDATE
        SET attempt_count = CASE
                WHEN current_bucket.window_started_at <= v_now - interval '1 hour' THEN 1
                ELSE current_bucket.attempt_count + 1 END,
            window_started_at = CASE
                WHEN current_bucket.window_started_at <= v_now - interval '1 hour' THEN v_now
                ELSE current_bucket.window_started_at END,
            updated_at = v_now
        RETURNING attempt_count, window_started_at INTO v_count, v_started;
        IF v_count > v_limit THEN
            v_allowed := false;
            v_retry := GREATEST(v_retry, GREATEST(1, pg_catalog.ceil(
                EXTRACT(EPOCH FROM (v_started + interval '1 hour' - v_now)))::integer));
        END IF;
    END LOOP;
    RETURN QUERY SELECT v_allowed, v_retry;
END
$$;

CREATE OR REPLACE FUNCTION vera_security.register_user(
    p_email text, p_password_hash text, p_session_hash text, p_csrf_token text
)
RETURNS TABLE(outcome text, user_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, vera_security, extensions
AS $$
DECLARE v_uid uuid;
BEGIN
    IF p_email IS NULL OR p_email <> pg_catalog.lower(pg_catalog.btrim(p_email))
       OR pg_catalog.length(p_email) > 320
       OR p_email !~ '^[^[:space:]@.][^[:space:]@]*@([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$'
       OR pg_catalog.split_part(p_email, '@', 1) ~ '\.\.'
       OR pg_catalog.split_part(p_email, '@', 1) ~ '\.$'
       OR p_password_hash IS NULL OR p_password_hash !~ '^\$2[aby]\$12\$[./A-Za-z0-9]{53}$'
       OR p_session_hash IS NULL OR p_session_hash !~ '^[0-9a-f]{64}$'
       OR p_csrf_token IS NULL OR pg_catalog.length(p_csrf_token) NOT BETWEEN 32 AND 128 THEN
        RETURN QUERY SELECT 'invalid'::text, NULL::uuid;
        RETURN;
    END IF;
    BEGIN
        INSERT INTO public.users(email, password_hash) VALUES (p_email, p_password_hash) RETURNING id INTO v_uid;
        INSERT INTO vera_security.user_sessions(user_id, session_token_hash, csrf_token)
        VALUES (v_uid, p_session_hash, p_csrf_token);
        INSERT INTO public.audit_logs(workspace_id, actor_user_id, action, resource_type, resource_id)
        VALUES (NULL, v_uid, 'account.registered', 'user', v_uid::text);
        RETURN QUERY SELECT 'ok'::text, v_uid;
    EXCEPTION WHEN unique_violation THEN
        RETURN QUERY SELECT 'unavailable'::text, NULL::uuid;
    WHEN OTHERS THEN
        RETURN QUERY SELECT 'error'::text, NULL::uuid;
    END;
END
$$;

ALTER FUNCTION vera_security.basic_registration_consume_rate_limit(text, text) OWNER TO vera_security_owner;
ALTER FUNCTION vera_security.register_user(text, text, text, text) OWNER TO vera_security_owner;
REVOKE ALL ON FUNCTION vera_security.basic_registration_consume_rate_limit(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION vera_security.register_user(text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION vera_security.basic_registration_consume_rate_limit(text, text) TO vera_app;
GRANT EXECUTE ON FUNCTION vera_security.register_user(text, text, text, text) TO vera_app;

DO $$
BEGIN
    IF EXISTS (
       SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
       WHERE n.nspname = 'vera_security' AND p.proname IN ('register_user', 'basic_registration_consume_rate_limit')
         AND (pg_catalog.pg_get_userbyid(p.proowner) <> 'vera_security_owner' OR p.prosecdef IS NOT TRUE
              OR NOT (p.proconfig @> ARRAY['search_path=pg_catalog, vera_security, extensions']::text[]))
    )
       OR NOT pg_catalog.has_function_privilege('vera_app', 'vera_security.register_user(text,text,text,text)', 'EXECUTE')
       OR NOT pg_catalog.has_function_privilege('vera_app', 'vera_security.basic_registration_consume_rate_limit(text,text)', 'EXECUTE')
       OR pg_catalog.has_table_privilege('vera_app', 'public.users', 'INSERT')
       OR pg_catalog.has_table_privilege('vera_app', 'public.users', 'UPDATE')
       OR pg_catalog.has_table_privilege('vera_app', 'public.users', 'DELETE')
       OR pg_catalog.has_table_privilege('vera_app', 'public.users', 'TRUNCATE')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.user_sessions', 'INSERT')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.user_sessions', 'UPDATE')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.user_sessions', 'DELETE')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.user_sessions', 'TRUNCATE')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.basic_registration_rate_buckets', 'INSERT')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.basic_registration_rate_buckets', 'UPDATE')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.basic_registration_rate_buckets', 'DELETE')
       OR pg_catalog.has_table_privilege('vera_app', 'vera_security.basic_registration_rate_buckets', 'TRUNCATE')
       OR pg_catalog.has_any_column_privilege('vera_app', 'public.users', 'INSERT')
       OR pg_catalog.has_any_column_privilege('vera_app', 'public.users', 'UPDATE')
       OR pg_catalog.has_any_column_privilege('vera_app', 'vera_security.user_sessions', 'INSERT')
       OR pg_catalog.has_any_column_privilege('vera_app', 'vera_security.user_sessions', 'UPDATE')
       OR pg_catalog.has_any_column_privilege('vera_app', 'vera_security.basic_registration_rate_buckets', 'INSERT')
       OR pg_catalog.has_any_column_privilege('vera_app', 'vera_security.basic_registration_rate_buckets', 'UPDATE')
 THEN
        RAISE EXCEPTION 'Basic registration routine ownership or least-privilege verification failed';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
        JOIN LATERAL pg_catalog.aclexplode(COALESCE(p.proacl, pg_catalog.acldefault('f', p.proowner))) a ON true
        WHERE n.nspname = 'vera_security' AND p.proname IN ('register_user', 'basic_registration_consume_rate_limit')
          AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'
    ) THEN RAISE EXCEPTION 'PUBLIC retains EXECUTE on a basic registration routine'; END IF;
END $$;

COMMIT;
