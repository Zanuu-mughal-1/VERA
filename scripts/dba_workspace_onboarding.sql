-- Optional operator queue. Execute after core and registration setup as DBA.
BEGIN;
DO $$
BEGIN
    IF current_setting('vera.onboarding_allow_db', true) IS DISTINCT FROM current_database() THEN
        RAISE EXCEPTION 'Set vera.onboarding_allow_db to the exact target database';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS vera_security.workspace_requests (
    user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    name varchar(200) NOT NULL CHECK (length(btrim(name)) > 0),
    requested_at timestamptz NOT NULL DEFAULT now()
);
-- Store only the originating session ID. Expiry or pruning must not cancel the request.
ALTER TABLE vera_security.workspace_requests ADD COLUMN IF NOT EXISTS session_id uuid;
REVOKE ALL ON vera_security.workspace_requests FROM PUBLIC, vera_app;
GRANT SELECT, INSERT ON vera_security.workspace_requests TO vera_security_owner;
GRANT SELECT, UPDATE, DELETE ON vera_security.workspace_requests TO vera_operator;

CREATE OR REPLACE FUNCTION vera_security.first_workspace_request(
    token_hash text, csrf text, requested_name text
) RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    actor uuid;
    originating_session uuid;
    pending text;
BEGIN
    SELECT s.user_id, s.id INTO actor, originating_session FROM vera_security.user_sessions s
    JOIN public.users u ON u.id = s.user_id
    WHERE s.session_token_hash = token_hash AND s.csrf_token = csrf
      AND s.revoked_at IS NULL AND s.expires_at > now() AND u.is_active
    FOR UPDATE OF s;
    IF actor IS NULL OR EXISTS (
        SELECT FROM vera_security.list_user_membership_workspace_ids(actor)
    ) THEN
        RETURN NULL;
    END IF;
    IF requested_name IS NOT NULL THEN
        INSERT INTO vera_security.workspace_requests(user_id, name, session_id)
        VALUES (actor, btrim(requested_name), originating_session) ON CONFLICT (user_id) DO NOTHING;
    END IF;
    SELECT name INTO pending FROM vera_security.workspace_requests WHERE user_id = actor;
    RETURN coalesce(pending, '');
END $$;
ALTER FUNCTION vera_security.first_workspace_request(text,text,text) OWNER TO vera_security_owner;
REVOKE ALL ON FUNCTION vera_security.first_workspace_request(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION vera_security.first_workspace_request(text,text,text) TO vera_app;

-- The operator creates the owner before deleting the locked request. Select the
-- workspace in that transaction without granting the operator session access.
CREATE OR REPLACE FUNCTION vera_security.activate_requested_workspace()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    UPDATE vera_security.user_sessions s SET active_workspace_id = NEW.workspace_id
    FROM vera_security.workspace_requests r
    WHERE r.user_id = NEW.user_id AND s.id = r.session_id AND s.user_id = NEW.user_id
      AND s.active_workspace_id IS NULL AND s.revoked_at IS NULL AND s.expires_at > clock_timestamp();
    RETURN NEW;
END $$;
ALTER FUNCTION vera_security.activate_requested_workspace() OWNER TO vera_security_owner;
REVOKE ALL ON FUNCTION vera_security.activate_requested_workspace() FROM PUBLIC;
DROP TRIGGER IF EXISTS activate_requested_workspace ON public.workspace_memberships;
CREATE TRIGGER activate_requested_workspace AFTER INSERT ON public.workspace_memberships
FOR EACH ROW WHEN (NEW.role = 'owner' AND NEW.is_active)
EXECUTE FUNCTION vera_security.activate_requested_workspace();
COMMIT;
