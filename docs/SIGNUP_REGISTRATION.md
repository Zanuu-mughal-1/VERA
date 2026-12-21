# Basic email and password registration

## Request and response

`POST /api/v1/auth/register` accepts `email` and `password` in a JSON object. The service trims, lowercases, NFC-normalizes, and IDNA-normalizes email addresses before validation and persistence. Passwords use the existing VERA rules, including the bcrypt UTF-8 byte limit. No email verification, OTP, or invitation is required.

The service hashes passwords with PostgreSQL pgcrypto bcrypt at cost 12. Raw passwords never reach the account persistence routine. A successful registration returns the user ID, a null active workspace, a CSRF token, and session expiry, and sets the secure `vera_session` cookie. Registration creates no workspace or membership. Duplicate email returns a generic registration-unavailable response.

HMAC-based registration counters are committed before bcrypt. Limits are 10 attempts per IP per hour and 3 per normalized email per hour. Successful and failed attempts count.

## Database boundary

`vera_security.register_user(text,text,text,text)` is the account persistence boundary. The `vera_security_owner` SECURITY DEFINER routine inserts the user, a session with no active workspace, and the `account.registered` audit row in one database transaction. The routine has a fixed `pg_catalog, vera_security, extensions` search path, PUBLIC execution revoked, and exact EXECUTE granted to `vera_app`.

`vera_security.basic_registration_consume_rate_limit(text,text)` uses a dedicated rate bucket table separate from login lockouts. Its SECURITY DEFINER owner has only the table and column privileges needed for its operations. The app role has no direct write access to users, sessions, or rate buckets.

The registration migration creates the rate bucket table and the narrow `vera_security_owner` grants and audit insert policy. The DBA installer creates and secures the two registration routines. It does not install the separate shared audit routine used by existing API, persistence, source, or operator audit callers.

## Migration architecture

Core and registration migrations use separate version histories. Registration has its own config, script directory, and `public.vera_registration_alembic_version` table. Its applied revision is `reg_0001_basic_registration`.

The registration migration requires the core database version `0002a_rls_reader_users_columns`. This is an explicit baseline guard retained for compatibility with the already-applied registration revision. The registration SQL does not depend on B03 tables or routines; `0003_b03_data_foundation` is not a registration prerequisite. The registration migration also checks that the database is `vera_signup_test` and refuses to adopt a pre-existing rate bucket table.

For an approved disposable test database, the intended sequence is:

```powershell
alembic -c alembic.ini -x target=test upgrade 0002a_rls_reader_users_columns
alembic -c alembic-registration.ini -x target=test upgrade head
psql -h 127.0.0.1 -p 5432 -U postgres -d vera_signup_test -v ON_ERROR_STOP=1 -f scripts/dba_basic_registration_security.sql
```

These commands are documentation only. No migrations or SQL were run while preparing this feature. The standalone registration stream does not create a second head in the core Alembic history and does not require B03/B04 or invitation objects.

## Tests

Offline API and service contracts are in `tests/test_basic_registration_api.py` and `tests/test_signup_validation.py`. Registration migration and installer contracts are in `tests/test_signup_schema.py`. PostgreSQL integration tests are in `tests/test_basic_registration_postgres.py`; they require `vera_signup_test`, `vera_test_admin`, `vera_app`, core revision `0002a_rls_reader_users_columns`, and registration revision `reg_0001_basic_registration`.