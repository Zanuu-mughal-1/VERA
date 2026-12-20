"""Apply security functions preflight, privileges, FORCE RLS, job-scoped policies, and triggers.

Revision ID: 0002_security_rls_and_functions
Revises: 0001_initial_schema
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "0002_security_rls_and_functions"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def _preflight_roles_and_security_functions() -> None:
    """Fail closed unless bootstrap roles, zero reachability, and DBA security functions exist."""
    op.execute(
        r"""
        DO $$
        DECLARE
            v_db text := pg_catalog.current_database();
            v_expected_owner text := CASE WHEN v_db ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
            v_fn_count integer;
            v_bad_fn text;
            v_rls_reader record;
            v_sec_owner record;
            v_op record;
            v_app record;
        BEGIN
            IF current_user IS DISTINCT FROM v_expected_owner THEN
                RAISE EXCEPTION '0002 must execute under SET ROLE % on % (current_user=%)',
                    v_expected_owner, v_db, current_user;
            END IF;

            IF NOT pg_catalog.pg_has_role(session_user, v_expected_owner, 'USAGE') THEN
                RAISE EXCEPTION 'session_user % lacks USAGE on %', session_user, v_expected_owner;
            END IF;

            SELECT rolcanlogin, rolsuper, rolbypassrls INTO v_rls_reader
            FROM pg_catalog.pg_roles WHERE rolname = 'vera_rls_reader';
            IF NOT FOUND OR v_rls_reader.rolcanlogin IS TRUE OR v_rls_reader.rolsuper IS TRUE OR v_rls_reader.rolbypassrls IS NOT TRUE THEN
                RAISE EXCEPTION 'Invalid role vera_rls_reader state';
            END IF;

            SELECT rolcanlogin, rolsuper, rolbypassrls INTO v_sec_owner
            FROM pg_catalog.pg_roles WHERE rolname = 'vera_security_owner';
            IF NOT FOUND OR v_sec_owner.rolcanlogin IS TRUE OR v_sec_owner.rolsuper IS TRUE OR v_sec_owner.rolbypassrls IS TRUE THEN
                RAISE EXCEPTION 'Invalid role vera_security_owner state';
            END IF;

            SELECT rolcanlogin, rolsuper, rolbypassrls, rolinherit INTO v_op
            FROM pg_catalog.pg_roles WHERE rolname = 'vera_operator';
            IF NOT FOUND OR v_op.rolcanlogin IS NOT TRUE OR v_op.rolsuper IS TRUE OR v_op.rolbypassrls IS TRUE THEN
                RAISE EXCEPTION 'Invalid role vera_operator state';
            END IF;

            SELECT rolcanlogin, rolsuper, rolbypassrls, rolinherit INTO v_app
            FROM pg_catalog.pg_roles WHERE rolname = 'vera_app';
            IF NOT FOUND OR v_app.rolcanlogin IS NOT TRUE OR v_app.rolsuper IS TRUE OR v_app.rolbypassrls IS TRUE THEN
                RAISE EXCEPTION 'Invalid role vera_app state';
            END IF;

            -- Zero reachability checks
            IF pg_catalog.pg_has_role('vera_operator', 'vera_admin', 'MEMBER')
               OR pg_catalog.pg_has_role('vera_operator', 'vera_admin', 'USAGE')
               OR pg_catalog.pg_has_role('vera_operator', 'vera_admin', 'SET')
               OR pg_catalog.pg_has_role('vera_app', 'vera_admin', 'MEMBER')
               OR pg_catalog.pg_has_role('vera_migrator', 'vera_rls_reader', 'MEMBER')
               OR pg_catalog.pg_has_role('vera_migrator', 'vera_security_owner', 'MEMBER')
               OR pg_catalog.pg_has_role('vera_admin', 'vera_rls_reader', 'MEMBER')
               OR pg_catalog.pg_has_role('vera_admin', 'vera_security_owner', 'MEMBER') THEN
                RAISE EXCEPTION 'Role zero-reachability invariant violated before 0002';
            END IF;

            -- Verify all 20 DBA security functions exist with expected owner, SECURITY DEFINER, safe search_path, and PUBLIC revoked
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
                RAISE EXCEPTION 'Missing DBA security functions from scripts/dba_security_functions_b02.sql (found % of 20)', v_fn_count;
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
                RAISE EXCEPTION 'DBA function % failed SECURITY DEFINER / owner / search_path / PUBLIC-revoke preflight', v_bad_fn;
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    _preflight_roles_and_security_functions()

    # 1. Schema-owner SECURITY INVOKER functions
    op.execute(
        """
        CREATE OR REPLACE FUNCTION vera_security.safe_uuid(p_val text)
        RETURNS uuid
        LANGUAGE plpgsql
        IMMUTABLE
        SECURITY INVOKER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF p_val IS NULL OR pg_catalog.btrim(p_val) = '' THEN
                RETURN NULL;
            END IF;
            RETURN pg_catalog.btrim(p_val)::uuid;
        EXCEPTION WHEN invalid_text_representation THEN
            RETURN NULL;
        END
        $$;
        """
    )

    op.execute(
        r"""
        CREATE OR REPLACE FUNCTION vera_security.trg_01_membership_invoker_guard()
        RETURNS trigger
        LANGUAGE plpgsql
        SECURITY INVOKER
        SET search_path = pg_catalog, vera_security
        AS $$
        DECLARE
            v_expected_owner text := CASE WHEN pg_catalog.current_database() ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
            v_is_privileged_invoker boolean := (
                current_user = 'vera_operator'
                OR pg_catalog.pg_has_role(current_user, v_expected_owner, 'USAGE')
            );
            v_actor_id uuid;
            v_ctx_ws_id uuid;
            v_row_ws_id uuid := CASE WHEN TG_OP = 'DELETE' THEN OLD.workspace_id ELSE NEW.workspace_id END;
            v_target_uid uuid := CASE WHEN TG_OP = 'DELETE' THEN OLD.user_id ELSE NEW.user_id END;
        BEGIN
            IF v_is_privileged_invoker THEN
                RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
            END IF;

            IF (TG_OP IN ('INSERT', 'UPDATE') AND NEW.role = 'owner')
               OR (TG_OP IN ('UPDATE', 'DELETE') AND OLD.role = 'owner') THEN
                RAISE EXCEPTION 'Runtime role % cannot mutate owner memberships', current_user;
            END IF;

            v_actor_id := vera_security.safe_uuid(pg_catalog.current_setting('app.current_user_id', true));
            v_ctx_ws_id := vera_security.safe_uuid(pg_catalog.current_setting('app.current_workspace_id', true));

            IF v_actor_id IS NULL OR v_ctx_ws_id IS NULL THEN
                RAISE EXCEPTION 'Runtime membership mutation requires app.current_user_id and app.current_workspace_id';
            END IF;

            IF v_ctx_ws_id IS DISTINCT FROM v_row_ws_id THEN
                RAISE EXCEPTION 'Cross-workspace membership mutation blocked';
            END IF;

            IF v_actor_id = v_target_uid THEN
                RAISE EXCEPTION 'Self-modification of workspace membership is forbidden';
            END IF;

            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END
        $$;
        """
    )

    # 2. Exact Privilege Matrix (REVOKE ALL PUBLIC -> explicit minimal grants)
    op.execute(
        """
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
        REVOKE ALL ON ALL TABLES IN SCHEMA vera_security FROM PUBLIC;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA vera_security FROM PUBLIC;
        REVOKE ALL ON FUNCTION vera_security.safe_uuid(text) FROM PUBLIC;
        REVOKE ALL ON FUNCTION vera_security.trg_01_membership_invoker_guard() FROM PUBLIC;

        -- vera_rls_reader: SELECT-only on tables read by RLS/lookup helpers (zero DML)
        GRANT USAGE ON SCHEMA public, vera_security TO vera_rls_reader;
        REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public, vera_security FROM vera_rls_reader;
        GRANT SELECT ON public.users, public.workspaces, public.workspace_memberships,
            public.jobs, public.job_grants, public.evaluation_runs, public.run_candidates
            TO vera_rls_reader;

        -- vera_security_owner: auth tables + narrow column grants on users & workspaces
        GRANT USAGE ON SCHEMA public, vera_security TO vera_security_owner;
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM vera_security_owner;
        GRANT SELECT, INSERT, UPDATE, DELETE ON vera_security.auth_login_attempts, vera_security.user_sessions
            TO vera_security_owner;
        GRANT SELECT (id, email, password_hash, is_active) ON public.users TO vera_security_owner;
        GRANT SELECT (id, permission_revision), UPDATE (permission_revision, updated_at)
            ON public.workspaces TO vera_security_owner;

        -- vera_operator: least-privilege provisioning & retention only (zero DDL, zero evidence/run tables)
        GRANT USAGE ON SCHEMA public, vera_security TO vera_operator;
        REVOKE ALL ON ALL TABLES IN SCHEMA public, vera_security FROM vera_operator;
        GRANT SELECT (id, email, is_active, created_at, updated_at),
              INSERT (id, email, password_hash, is_active),
              UPDATE (email, password_hash, is_active, updated_at)
            ON public.users TO vera_operator;
        GRANT SELECT, INSERT ON public.workspaces TO vera_operator;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.workspace_memberships TO vera_operator;
        GRANT INSERT ON public.audit_logs TO vera_operator;

        -- vera_app: runtime application & worker role (zero vera_security tables, zero users.password_hash SELECT)
        GRANT USAGE ON SCHEMA public, vera_security TO vera_app;
        REVOKE ALL ON ALL TABLES IN SCHEMA public, vera_security FROM vera_app;
        GRANT SELECT (id, email, is_active, created_at, updated_at) ON public.users TO vera_app;
        GRANT SELECT ON public.workspaces TO vera_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.workspace_memberships, public.job_grants TO vera_app;
        GRANT SELECT, INSERT, UPDATE ON public.jobs, public.job_versions, public.candidates,
            public.applications, public.evaluation_runs, public.evaluation_tasks
            TO vera_app;
        GRANT SELECT, INSERT ON public.run_candidates, public.run_candidate_matches, public.audit_logs TO vera_app;

        GRANT EXECUTE ON FUNCTION vera_security.safe_uuid(text)
            TO vera_app, vera_operator, vera_rls_reader, vera_security_owner;
        GRANT EXECUTE ON FUNCTION vera_security.trg_01_membership_invoker_guard()
            TO vera_app, vera_operator;
        """
    )

    # 3. Enable & FORCE ROW LEVEL SECURITY across all 12 workspace-scoped public tables
    for tbl in (
        "workspaces",
        "workspace_memberships",
        "jobs",
        "job_versions",
        "job_grants",
        "candidates",
        "applications",
        "evaluation_runs",
        "evaluation_tasks",
        "run_candidates",
        "run_candidate_matches",
        "audit_logs",
    ):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")

    # 4. Command-specific RLS policies (runtime vera_app, narrow vera_operator, vera_security_owner, and schema owner)
    op.execute(
        r"""
        -- workspaces
        CREATE POLICY workspaces_app_select ON public.workspaces
            FOR SELECT TO vera_app USING (vera_security.is_active_workspace_member(id));
        CREATE POLICY workspaces_operator_select ON public.workspaces
            FOR SELECT TO vera_operator USING (true);
        CREATE POLICY workspaces_operator_insert ON public.workspaces
            FOR INSERT TO vera_operator WITH CHECK (true);
        CREATE POLICY workspaces_sec_owner_select_rev ON public.workspaces
            FOR SELECT TO vera_security_owner USING (true);
        CREATE POLICY workspaces_sec_owner_update_rev ON public.workspaces
            FOR UPDATE TO vera_security_owner USING (true) WITH CHECK (true);

        -- workspace_memberships
        CREATE POLICY wm_app_select ON public.workspace_memberships
            FOR SELECT TO vera_app USING (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY wm_app_insert ON public.workspace_memberships
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY wm_app_update ON public.workspace_memberships
            FOR UPDATE TO vera_app
            USING (vera_security.is_active_workspace_member(workspace_id))
            WITH CHECK (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY wm_app_delete ON public.workspace_memberships
            FOR DELETE TO vera_app USING (vera_security.is_active_workspace_member(workspace_id));

        CREATE POLICY wm_operator_select ON public.workspace_memberships
            FOR SELECT TO vera_operator USING (true);
        CREATE POLICY wm_operator_insert ON public.workspace_memberships
            FOR INSERT TO vera_operator WITH CHECK (true);
        CREATE POLICY wm_operator_update ON public.workspace_memberships
            FOR UPDATE TO vera_operator USING (true) WITH CHECK (true);
        CREATE POLICY wm_operator_delete ON public.workspace_memberships
            FOR DELETE TO vera_operator USING (true);

        -- jobs (restricted jobs require explicit job_grant on read/update)
        CREATE POLICY jobs_app_select ON public.jobs
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, id));
        CREATE POLICY jobs_app_insert ON public.jobs
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY jobs_app_update ON public.jobs
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, id))
            WITH CHECK (vera_security.is_active_workspace_member(workspace_id));

        -- job_versions
        CREATE POLICY jv_app_select ON public.job_versions
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY jv_app_insert ON public.job_versions
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY jv_app_update ON public.job_versions
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        -- job_grants
        CREATE POLICY jg_app_select ON public.job_grants
            FOR SELECT TO vera_app USING (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY jg_app_insert ON public.job_grants
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY jg_app_update ON public.job_grants
            FOR UPDATE TO vera_app
            USING (vera_security.is_active_workspace_member(workspace_id))
            WITH CHECK (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY jg_app_delete ON public.job_grants
            FOR DELETE TO vera_app USING (vera_security.is_active_workspace_member(workspace_id));

        -- candidates
        CREATE POLICY cand_app_select ON public.candidates
            FOR SELECT TO vera_app USING (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY cand_app_insert ON public.candidates
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY cand_app_update ON public.candidates
            FOR UPDATE TO vera_app
            USING (vera_security.is_active_workspace_member(workspace_id))
            WITH CHECK (vera_security.is_active_workspace_member(workspace_id));

        -- applications
        CREATE POLICY app_app_select ON public.applications
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY app_app_insert ON public.applications
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY app_app_update ON public.applications
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        -- evaluation_runs
        CREATE POLICY er_app_select ON public.evaluation_runs
            FOR SELECT TO vera_app USING (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY er_app_insert ON public.evaluation_runs
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));
        CREATE POLICY er_app_update ON public.evaluation_runs
            FOR UPDATE TO vera_app
            USING (vera_security.is_job_accessible(workspace_id, job_id))
            WITH CHECK (vera_security.is_job_accessible(workspace_id, job_id));

        -- evaluation_tasks
        CREATE POLICY et_app_select ON public.evaluation_tasks
            FOR SELECT TO vera_app USING (vera_security.is_run_accessible(workspace_id, run_id));
        CREATE POLICY et_app_insert ON public.evaluation_tasks
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_run_accessible(workspace_id, run_id));
        CREATE POLICY et_app_update ON public.evaluation_tasks
            FOR UPDATE TO vera_app
            USING (vera_security.is_run_accessible(workspace_id, run_id))
            WITH CHECK (vera_security.is_run_accessible(workspace_id, run_id));

        -- run_candidates
        CREATE POLICY rc_app_select ON public.run_candidates
            FOR SELECT TO vera_app USING (vera_security.is_run_accessible(workspace_id, run_id));
        CREATE POLICY rc_app_insert ON public.run_candidates
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_run_accessible(workspace_id, run_id));

        -- run_candidate_matches
        CREATE POLICY rcm_app_select ON public.run_candidate_matches
            FOR SELECT TO vera_app USING (vera_security.is_run_candidate_accessible(workspace_id, run_candidate_id));
        CREATE POLICY rcm_app_insert ON public.run_candidate_matches
            FOR INSERT TO vera_app WITH CHECK (vera_security.is_run_candidate_accessible(workspace_id, run_candidate_id));

        -- audit_logs
        CREATE POLICY audit_app_select ON public.audit_logs
            FOR SELECT TO vera_app USING (vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY audit_app_insert ON public.audit_logs
            FOR INSERT TO vera_app WITH CHECK (workspace_id IS NULL OR vera_security.is_active_workspace_member(workspace_id));
        CREATE POLICY audit_operator_insert ON public.audit_logs
            FOR INSERT TO vera_operator WITH CHECK (true);

        -- Schema-owner provisioning/admin policies (vera_admin on dev/prod; vera_test_owner on *_test)
        DO $$
        DECLARE
            v_owner_role text := CASE WHEN pg_catalog.current_database() ~ '^.*_test$' THEN 'vera_test_owner' ELSE 'vera_admin' END;
            v_tbl text;
        BEGIN
            EXECUTE pg_catalog.format('GRANT EXECUTE ON FUNCTION vera_security.trg_01_membership_invoker_guard() TO %I', v_owner_role);
            FOREACH v_tbl IN ARRAY ARRAY[
                'workspaces', 'workspace_memberships', 'jobs', 'job_versions', 'job_grants',
                'candidates', 'applications', 'evaluation_runs', 'evaluation_tasks',
                'run_candidates', 'run_candidate_matches', 'audit_logs'
            ]
            LOOP
                EXECUTE pg_catalog.format('CREATE POLICY owner_select ON public.%I FOR SELECT TO %I USING (true)', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_insert ON public.%I FOR INSERT TO %I WITH CHECK (true)', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_update ON public.%I FOR UPDATE TO %I USING (true) WITH CHECK (true)', v_tbl, v_owner_role);
                EXECUTE pg_catalog.format('CREATE POLICY owner_delete ON public.%I FOR DELETE TO %I USING (true)', v_tbl, v_owner_role);
            END LOOP;
        END
        $$;
        """
    )

    # 5. Attach security & permission-revision triggers
    op.execute(
        """
        CREATE TRIGGER trg_01_membership_invoker_guard
            BEFORE INSERT OR UPDATE OR DELETE ON public.workspace_memberships
            FOR EACH ROW EXECUTE FUNCTION vera_security.trg_01_membership_invoker_guard();

        CREATE TRIGGER trg_02_membership_hierarchy_and_cleanup
            BEFORE INSERT OR UPDATE OR DELETE ON public.workspace_memberships
            FOR EACH ROW EXECUTE FUNCTION vera_security.trg_02_membership_hierarchy_and_cleanup();

        CREATE TRIGGER trg_03_bump_perm_rev_memberships
            AFTER INSERT OR UPDATE OR DELETE ON public.workspace_memberships
            FOR EACH ROW EXECUTE FUNCTION vera_security.trg_bump_permission_revision();

        CREATE TRIGGER trg_03_bump_perm_rev_job_grants
            AFTER INSERT OR UPDATE OR DELETE ON public.job_grants
            FOR EACH ROW EXECUTE FUNCTION vera_security.trg_bump_permission_revision();

        CREATE TRIGGER trg_03_bump_perm_rev_jobs
            AFTER UPDATE OF is_restricted ON public.jobs
            FOR EACH ROW EXECUTE FUNCTION vera_security.trg_bump_permission_revision();

        CREATE TRIGGER trg_03_bump_perm_rev_users
            AFTER UPDATE OF is_active ON public.users
            FOR EACH ROW EXECUTE FUNCTION vera_security.trg_bump_permission_revision();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_03_bump_perm_rev_users ON public.users;
        DROP TRIGGER IF EXISTS trg_03_bump_perm_rev_jobs ON public.jobs;
        DROP TRIGGER IF EXISTS trg_03_bump_perm_rev_job_grants ON public.job_grants;
        DROP TRIGGER IF EXISTS trg_03_bump_perm_rev_memberships ON public.workspace_memberships;
        DROP TRIGGER IF EXISTS trg_02_membership_hierarchy_and_cleanup ON public.workspace_memberships;
        DROP TRIGGER IF EXISTS trg_01_membership_invoker_guard ON public.workspace_memberships;
        """
    )

    op.execute(
        """
        DO $$
        DECLARE
            v_pol record;
        BEGIN
            FOR v_pol IN
                SELECT schemaname, tablename, policyname
                FROM pg_catalog.pg_policies
                WHERE schemaname = 'public'
                  AND tablename IN (
                      'workspaces', 'workspace_memberships', 'jobs', 'job_versions', 'job_grants',
                      'candidates', 'applications', 'evaluation_runs', 'evaluation_tasks',
                      'run_candidates', 'run_candidate_matches', 'audit_logs'
                  )
            LOOP
                EXECUTE pg_catalog.format(
                    'DROP POLICY IF EXISTS %I ON %I.%I',
                    v_pol.policyname, v_pol.schemaname, v_pol.tablename
                );
            END LOOP;
        END
        $$;
        """
    )

    for tbl in (
        "audit_logs",
        "run_candidate_matches",
        "run_candidates",
        "evaluation_tasks",
        "evaluation_runs",
        "applications",
        "candidates",
        "job_grants",
        "job_versions",
        "jobs",
        "workspace_memberships",
        "workspaces",
    ):
        op.execute(f"ALTER TABLE public.{tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} DISABLE ROW LEVEL SECURITY;")

    op.execute(
        """
        DROP FUNCTION IF EXISTS vera_security.trg_01_membership_invoker_guard();
        DROP FUNCTION IF EXISTS vera_security.safe_uuid(text);

        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM vera_app, vera_operator, vera_security_owner, vera_rls_reader;
        REVOKE ALL ON ALL TABLES IN SCHEMA vera_security FROM vera_app, vera_operator, vera_security_owner, vera_rls_reader;
        REVOKE USAGE ON SCHEMA public, vera_security FROM vera_app, vera_operator, vera_security_owner, vera_rls_reader;
        """
    )
