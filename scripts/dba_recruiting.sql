-- Requires core 0003 or later. Apply as DBA with an explicit database allowlist.
BEGIN;
DO $$
BEGIN
 IF current_setting('vera.recruiting_allow_db',true) IS DISTINCT FROM current_database()
 THEN RAISE EXCEPTION 'Set vera.recruiting_allow_db to the exact database name'; END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.recruiting_records (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 workspace_id uuid NOT NULL REFERENCES public.workspaces(id),
 job_id uuid,
 application_id uuid,
 author uuid NOT NULL REFERENCES public.users(id),
 kind text NOT NULL,
 state text NOT NULL,
 delivery text,
 receipt text,
 dispatched_by uuid REFERENCES public.users(id),
 details jsonb NOT NULL DEFAULT '{}',
 starts_at timestamptz,
 ends_at timestamptz,
 revision int NOT NULL DEFAULT 1,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(application_id IS NULL OR job_id IS NOT NULL),
 CHECK((starts_at IS NULL AND ends_at IS NULL) OR
       (starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at)),
 FOREIGN KEY(workspace_id, job_id) REFERENCES public.jobs(workspace_id,id),
 FOREIGN KEY(workspace_id, job_id, application_id) REFERENCES public.applications(workspace_id,job_id,id)
);
CREATE INDEX IF NOT EXISTS recruiting_records_scope ON public.recruiting_records(workspace_id,job_id,created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS recruiting_preferences ON public.recruiting_records(workspace_id,author)
 WHERE kind='preferences';
CREATE UNIQUE INDEX IF NOT EXISTS recruiting_worker ON public.recruiting_records(workspace_id,author)
 WHERE kind='worker';
CREATE UNIQUE INDEX IF NOT EXISTS recruiting_career ON public.recruiting_records(workspace_id,job_id)
 WHERE kind='career' AND state='published';
ALTER TABLE public.recruiting_records ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.recruiting_records FROM PUBLIC;
GRANT SELECT,INSERT,UPDATE,DELETE ON public.recruiting_records TO vera_app;
DROP POLICY IF EXISTS recruiting_scope ON public.recruiting_records;
CREATE POLICY recruiting_scope ON public.recruiting_records TO vera_app USING (
 vera_security.is_active_workspace_member(workspace_id)
 AND (job_id IS NULL OR vera_security.is_job_accessible(workspace_id,job_id))
 AND (kind NOT IN ('preferences','search') OR author=nullif(current_setting('app.current_user_id',true),'')::uuid)
);

-- Enforce conflicts even for two restricted jobs that are invisible to each other.
CREATE TABLE IF NOT EXISTS vera_security.interview_slots (
 record_id uuid PRIMARY KEY REFERENCES public.recruiting_records(id) ON DELETE CASCADE,
 workspace_id uuid NOT NULL, host uuid NOT NULL, application_id uuid NOT NULL,
 slot tstzrange NOT NULL
);
REVOKE ALL ON vera_security.interview_slots FROM PUBLIC,vera_app;
CREATE OR REPLACE FUNCTION vera_security.reserve_interview()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NEW.kind NOT IN ('interview','call') THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(NEW.workspace_id::text,41));
 DELETE FROM vera_security.interview_slots WHERE record_id=NEW.id;
 IF NEW.state='scheduled' THEN
   IF EXISTS (SELECT FROM vera_security.interview_slots WHERE workspace_id=NEW.workspace_id
       AND (host=NEW.author OR application_id=NEW.application_id)
       AND slot && tstzrange(NEW.starts_at,NEW.ends_at,'[)')) THEN
     RAISE EXCEPTION 'Schedule conflict' USING ERRCODE='23P01';
   END IF;
   INSERT INTO vera_security.interview_slots VALUES
     (NEW.id,NEW.workspace_id,NEW.author,NEW.application_id,tstzrange(NEW.starts_at,NEW.ends_at,'[)'));
 END IF;
 RETURN NEW;
END $$;
GRANT SELECT, INSERT, DELETE ON vera_security.interview_slots TO vera_security_owner;
ALTER FUNCTION vera_security.reserve_interview() OWNER TO vera_security_owner;
REVOKE ALL ON FUNCTION vera_security.reserve_interview() FROM PUBLIC;
DROP TRIGGER IF EXISTS reserve_interview ON public.recruiting_records;
CREATE TRIGGER reserve_interview AFTER INSERT OR UPDATE OF state ON public.recruiting_records
 FOR EACH ROW EXECUTE FUNCTION vera_security.reserve_interview();

-- Public readers see only the explicitly approved copy while its job remains current.
CREATE OR REPLACE FUNCTION vera_security.career_page(page_id uuid)
RETURNS TABLE(title text,description text,apply_url text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT r.details->>'title', r.details->>'description', r.details->>'apply_url'
 FROM public.recruiting_records r JOIN public.jobs j ON j.id=r.job_id AND j.workspace_id=r.workspace_id
 WHERE r.id=page_id AND r.kind='career' AND r.state='published' AND j.status='open'
 AND NOT j.is_restricted AND j.current_version::text=r.details->>'version'
$$;
GRANT SELECT (id,workspace_id,job_id,kind,state,details) ON public.recruiting_records TO vera_rls_reader;
ALTER FUNCTION vera_security.career_page(uuid) OWNER TO vera_rls_reader;
REVOKE ALL ON FUNCTION vera_security.career_page(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION vera_security.career_page(uuid) TO vera_app;
COMMIT;
