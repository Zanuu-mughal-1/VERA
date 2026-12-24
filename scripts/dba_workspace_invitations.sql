-- Run as DBA after workspace onboarding. The app cannot update an invitation.
BEGIN;
DO $$
BEGIN
    IF current_setting('vera.onboarding_allow_db', true) IS DISTINCT FROM current_database() THEN
        RAISE EXCEPTION 'Set vera.onboarding_allow_db to the exact target database';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS vera_security.workspace_invitations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    workspace_name text NOT NULL,
    inviter uuid NOT NULL,
    recipient uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('admin','recruiter','hiring_manager','interviewer','viewer')),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '7 days',
    FOREIGN KEY (workspace_id, inviter)
        REFERENCES public.workspace_memberships(workspace_id, user_id) ON DELETE CASCADE,
    UNIQUE (recipient, workspace_id),
    CHECK (inviter <> recipient)
);
ALTER TABLE vera_security.workspace_invitations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON vera_security.workspace_invitations FROM PUBLIC, vera_app;
GRANT SELECT, DELETE, INSERT (workspace_id, workspace_name, inviter, recipient, role)
    ON vera_security.workspace_invitations TO vera_app;
DROP POLICY IF EXISTS invitation_access ON vera_security.workspace_invitations;
CREATE POLICY invitation_access ON vera_security.workspace_invitations TO vera_app
    USING (recipient = nullif(current_setting('app.current_user_id', true), '')::uuid
           OR vera_security.is_active_workspace_member(workspace_id))
    WITH CHECK (inviter = nullif(current_setting('app.current_user_id', true), '')::uuid
                AND vera_security.is_active_workspace_member(workspace_id));

-- Direct admission and changes in the sender's authority invalidate pending offers.
CREATE OR REPLACE FUNCTION vera_security.clear_workspace_invitations()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    DELETE FROM vera_security.workspace_invitations
    WHERE workspace_id = NEW.workspace_id AND (recipient = NEW.user_id OR inviter = NEW.user_id);
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION vera_security.clear_workspace_invitations() FROM PUBLIC;
DROP TRIGGER IF EXISTS clear_workspace_invitations ON public.workspace_memberships;
CREATE TRIGGER clear_workspace_invitations AFTER INSERT OR UPDATE OF role, is_active
ON public.workspace_memberships FOR EACH ROW EXECUTE FUNCTION vera_security.clear_workspace_invitations();
COMMIT;
