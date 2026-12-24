# Basic email and password registration

## Request and response

`POST /api/v1/auth/register` accepts `email` and `password` in a JSON object. The service trims, lowercases, NFC-normalizes, and IDNA-normalizes email addresses before validation and persistence. Passwords use the existing VERA rules, including the bcrypt UTF-8 byte limit. No email verification, OTP, or invitation is required.

The service hashes passwords with PostgreSQL pgcrypto bcrypt at cost 12. Raw passwords never reach the account persistence routine. A successful registration returns the user ID, a null active workspace, a CSRF token, and session expiry, and sets the secure `vera_session` cookie. Registration creates no workspace or membership. Duplicate email returns a generic registration-unavailable response.

HMAC-based registration counters are committed before bcrypt. Limits are 10 attempts per IP per hour and 3 per normalized email per hour. Successful and failed attempts count.

## Database boundary

`vera_security.register_user(text,text,text,text)` is the account persistence boundary. The `vera_security_owner` SECURITY DEFINER routine inserts the user, a session with no active workspace, and the `account.registered` audit row in one database transaction. The routine has a fixed `pg_catalog, vera_security, extensions` search path, PUBLIC execution revoked, and exact EXECUTE granted to `vera_app`.

`vera_security.basic_registration_consume_rate_limit(text,text)` uses a dedicated rate bucket table separate from login lockouts. Its SECURITY DEFINER owner has only the table and column privileges needed for its operations. The app role has no direct write access to users, sessions, or rate buckets.

The registration migration creates the rate bucket table and the narrow `vera_security_owner` grants and audit insert policy. The DBA installer creates and secures the two registration routines. It does not install the separate shared audit routine used by existing API, persistence, source, or operator audit callers.

## Existing installations

Rerun the updated DBA registration installer using the appropriate target procedure below. It narrows the audit insert policy to the registering user’s own account event. The earlier policy referenced a workspace function that the registration role could not execute, causing signup to roll back. No additional grants are needed.

## Migration architecture & core compatibility

Core and registration migrations use separate version histories. Registration has its own config (`alembic-registration.ini`), script directory (`alembic_registration/`), and `public.vera_registration_alembic_version` table. Its applied revision is `reg_0001_basic_registration` (`down_revision = None`). It does not create a second head in the core Alembic history.

Both `alembic_registration/versions/0001_basic_registration.py` and `scripts/dba_basic_registration_security.sql` accept databases whose core Alembic revision is in the explicitly supported lineage:

- `0002a_rls_reader_users_columns`
- `0003_b03_data_foundation`
- `0004_b04_retrieval`
- `0005_b04_relationship_integrity`

The registration migration also explicitly verifies that `public.users(id, email, password_hash)`, `vera_security.user_sessions(user_id, session_token_hash, csrf_token)`, `public.audit_logs(workspace_id, actor_user_id, action, resource_type, resource_id, trace_id, metadata_json)`, and `vera_security.is_active_workspace_member(uuid)` exist before executing DDL.

## Deployment modes (test vs DBA-controlled dev/prod)

### A. Automated test database (`vera_signup_test`)

Automated test execution remains strictly restricted to `vera_test_admin` at `127.0.0.1:5432/vera_signup_test`:

```powershell
alembic -c alembic.ini -x target=test upgrade 0002a_rls_reader_users_columns  # or head (0005)
alembic -c alembic-registration.ini -x target=test upgrade head
psql -h 127.0.0.1 -p 5432 -U postgres -d vera_signup_test -v ON_ERROR_STOP=1 -f scripts/dba_basic_registration_security.sql
```

### B. DBA-controlled dev/prod installation

Non-test registration migrations require an explicit target (`-x target=dev` or `-x target=prod`) AND `-x confirm_db=<exact_database_name>` matching both the configured `DATABASE_MIGRATION_URL` database and `current_database()`. Test credentials (`vera_test_admin`, `vera_test_owner`) and `*_test` databases are rejected in non-test mode.

```powershell
# 1. Ensure core Alembic revision is in 0002a..0005
alembic -c alembic-registration.ini -x target=prod -x confirm_db=<exact_db_name> upgrade head

# 2. As PostgreSQL superuser, explicitly authorize current_database() and install routines
psql -h <host> -p <port> -U postgres -d <exact_db_name> -v ON_ERROR_STOP=1 -c "SET vera.registration_allow_db = '<exact_db_name>';" -f scripts/dba_basic_registration_security.sql
```

### Rollback considerations

`downgrade()` refuses to drop `vera_security.basic_registration_rate_buckets` while registration routines still exist or while rate-limit history rows remain. Remove routines first via DBA procedure before downgrading.

## Tests

Offline API, validation, and schema contract tests are in `tests/test_basic_registration_api.py`, `tests/test_signup_validation.py`, and `tests/test_signup_schema.py`. Live PostgreSQL integration tests are in `tests/test_basic_registration_postgres.py`; they require `TEST_DATABASE_ADMIN_URL` (`vera_test_admin`) and `TEST_DATABASE_URL` (`vera_app`) targeting strictly `127.0.0.1:5432/vera_signup_test`.