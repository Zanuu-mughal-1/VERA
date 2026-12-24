-- Local recovery requires an operator-issued, high-entropy single-use code.
BEGIN;
DO $$
BEGIN
 IF current_setting('vera.recovery_allow_db', true) IS DISTINCT FROM current_database() THEN
   RAISE EXCEPTION 'Set vera.recovery_allow_db to the exact database name';
 END IF;
END $$;

CREATE TABLE IF NOT EXISTS vera_security.recovery_codes (
 user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
 digest text NOT NULL UNIQUE CHECK(digest ~ '^[a-f0-9]{64}$'),
 expires_at timestamptz NOT NULL
);
REVOKE ALL ON vera_security.recovery_codes FROM PUBLIC, vera_app;
GRANT SELECT, INSERT, UPDATE ON vera_security.recovery_codes TO vera_operator;
GRANT SELECT, DELETE ON vera_security.recovery_codes TO vera_security_owner;
GRANT UPDATE(password_hash, updated_at) ON public.users TO vera_security_owner;
DROP POLICY IF EXISTS audit_recovery ON public.audit_logs;
CREATE POLICY audit_recovery ON public.audit_logs FOR INSERT TO vera_security_owner
 WITH CHECK (workspace_id IS NULL AND action='account.recovered'
             AND resource_type='user' AND resource_id=actor_user_id::text);

CREATE OR REPLACE FUNCTION vera_security.invalidate_recovery()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 DELETE FROM vera_security.recovery_codes WHERE user_id=NEW.id;
 RETURN NEW;
END $$;
ALTER FUNCTION vera_security.invalidate_recovery() OWNER TO vera_security_owner;
REVOKE ALL ON FUNCTION vera_security.invalidate_recovery() FROM PUBLIC;
DROP TRIGGER IF EXISTS invalidate_recovery ON public.users;
CREATE TRIGGER invalidate_recovery AFTER UPDATE OF password_hash,email,is_active ON public.users
FOR EACH ROW EXECUTE FUNCTION vera_security.invalidate_recovery();

CREATE OR REPLACE FUNCTION vera_security.recover_account(p_email text,p_digest text,p_hash text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE
 uid uuid;
BEGIN
 IF p_hash IS NULL OR p_hash !~ '^[$]2[aby][$]12[$][./A-Za-z0-9]{53}$' THEN RETURN false; END IF;
 SELECT u.id INTO uid FROM public.users u
 WHERE lower(u.email)=p_email AND u.is_active FOR UPDATE;
 IF uid IS NULL THEN RETURN false; END IF;
 DELETE FROM vera_security.recovery_codes
 WHERE user_id=uid AND digest=p_digest AND expires_at > clock_timestamp();
 IF NOT FOUND THEN RETURN false; END IF;
 UPDATE public.users SET password_hash=p_hash,updated_at=clock_timestamp() WHERE id=uid;
 PERFORM vera_security.auth_revoke_all_user_sessions(uid);
 INSERT INTO public.audit_logs(workspace_id,actor_user_id,action,resource_type,resource_id)
 VALUES(NULL,uid,'account.recovered','user',uid::text);
 RETURN true;
END $$;
ALTER FUNCTION vera_security.recover_account(text,text,text) OWNER TO vera_security_owner;
REVOKE ALL ON FUNCTION vera_security.recover_account(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION vera_security.recover_account(text,text,text) TO vera_app;
COMMIT;
