# Local development on Linux

Run `bash scripts/vera-local.sh` from the repository root and visit http://127.0.0.1:8501/. Use Ctrl+C to stop Flask and the workspace operator. The local database stays running until `bash scripts/vera-local.sh stop-db` or system shutdown. The next launch restarts it. Data and credentials stay under `~/.local/share/vera-dev` outside Git. Keep that directory private. Do not run initialization again on an existing cluster.

This launcher is for loopback development. It uses PostgreSQL on 127.0.0.1 port 55483, the Flask development server on port 8501 and HTTP session cookies. Do not expose either port to other machines. The launcher supplies credentials to the respective processes. It does not modify your project .env.

## First installation on another Linux machine

Install the Python requirements in .venv. Supply PostgreSQL 18 server and client tools on PATH with pgcrypto and pgvector. Run `bash scripts/vera-local.sh init` once as a regular user. The launcher also recognizes a relocated PostgreSQL installation under ~/.local/share/vera-dev/pg. Initialization refuses to overwrite an existing database.

## Upgrading a local installation

For an existing Linux development database, run `bash scripts/vera-local.sh upgrade-access` once and restart the web process and workspace operator. New installations include onboarding, invitations and recovery. The upgrade preserves existing users and workspace requests. Requests created before this upgrade still use the browser selection fallback.

The launcher creates private uploads and sources directories under its state directory. If launching manually, point the web process and worker at the same private VERA_UPLOAD_ROOT and VERA_SOURCE_STORAGE_ROOT outside the web root. VERA_LOCAL_PGPORT and VERA_LOCAL_PORT override the default loopback ports.

## Recovering an account

After verifying the account holder’s identity, the local operator runs `bash scripts/vera-local.sh recover user@example.org` in a trusted interactive terminal. Give the code privately to the account holder. No email is sent. The code expires after 15 minutes and issuing another replaces it. Choose **Forgot your password?** on sign-in, enter the email, code and new password, then sign in again. Successful recovery invalidates existing sessions. Do not save codes in logs or tickets.

For manual installations, run scripts/dba_recovery.sql as the DBA after core and registration setup with PGOPTIONS set to `-c vera.recovery_allow_db=DATABASE_NAME` using the exact target name.

## Using the workspace

1. Sign up using a work email and password. Submit a workspace name once. The page checks the request every five seconds. The operator creates the workspace and owner membership, records audit events and selects it for the originating session in one transaction if that session is still valid and has no selection. Only accounts without a membership history in the membership table are eligible. To join an existing team, share your account ID with its administrator. Existing members can find their own ID under Team.
2. On Jobs, create a draft with responsibilities and skills, then approve it as hiring manager. Open jobs support adding a candidate by reference. Use a stable code such as CAND-1042 without personal information. Codes are case-insensitive and scoped to a job. The same code reopens the application.
3. Attach a résumé under Sources. Return to the job to update a stage. Saving a stage records the change and does not send messages, decline candidates or issue offers. Refresh if another recruiter saved an edit first.
4. AI evaluation is separate. Manual intake does not submit documents for grading. The existing batch evaluation uses its own identity matching, so do not assume that a new batch will update an existing manual application.

## Inviting a teammate

Under Team, enter the registered account ID, select a subordinate role and choose **Invite for 7 days**. The invitation appears in the recipient’s workspace after refresh or **Check access**. The recipient can accept once. Use **Refresh team** to see the new membership. **Add immediately** still grants direct access. The sender can withdraw pending invitations under Team. Neither option sends email. Removing the inviter or changing their membership invalidates pending invitations. A direct grant clears pending invitations for that recipient in the workspace.

On the sourcing page, enter a candidate reference such as CAND-1042 to see matching applications in accessible jobs. Use nonpersonal codes only. The reference goes into the request URL and can appear in server logs. External candidate discovery remains unavailable.

## Optional hosted reviews

Self-created workspaces use a self- slug prefix and need explicit spending approval. Retrieve your workspace and user IDs from the authenticated responses at /api/v1/workspaces and /api/v1/auth/me. Set VERA_PAID_WORKSPACE_IDS to the approved workspace UUIDs separated by commas. Configure the chosen provider and key in the server environment. Restart Flask. Keep a separate terminal open for each authorized evaluation worker.

```bash
bash scripts/vera-local.sh worker --workspace-id WORKSPACE_UUID --actor-user-id USER_UUID
```

Review the provider and charges before submitting. No automatic spending cap has been implemented. Keep paid access disabled until you have an appropriate provider-side limit. The local ML adapter remains deferred.

## Existing PostgreSQL installations

Use a DBA connection to the intended database after core and registration setup. Set the session parameter vera.onboarding_allow_db to the exact database name before running scripts/dba_workspace_onboarding.sql and then scripts/dba_workspace_invitations.sql. The invitation table enables the in-app invitation controls. Enable VERA_WORKSPACE_REQUESTS=true in the web process. Run `python -m scripts.run_workspace_requests` separately with DATABASE_ADMIN_URL for vera_operator. Keep operator credentials out of the web process. Without the optional installer and worker, leave the flag off and use administrator-managed membership. Stop the operator and turn off the flag to pause new onboarding. Pending requests remain stored.

See [Recruiting and operations](RECRUITING.md) for the recruiting database upgrade, activity views and gateway setup.
