#!/usr/bin/env bash
# Local development only. Keep the database and operator credentials outside the checkout.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
state="$HOME/.local/share/vera-dev"
mkdir -p "$state"
export PATH="$state/pg/lib/postgresql/18/bin:$PATH"
export PGDATA="$state/data" PGHOST=127.0.0.1 PGPORT="${VERA_LOCAL_PGPORT:-55483}" PGDATABASE=vera_dev PGUSER=postgres
web_port="${VERA_LOCAL_PORT:-8501}"
for port in "$PGPORT" "$web_port"; do
    [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || { echo "Invalid local port" >&2; exit 2; }
done
python_bin=.venv/bin/python
start_database() {
    if ! pg_ctl status >/dev/null; then
        pg_ctl -o "-k $state -h 127.0.0.1 -p $PGPORT -c jit=off" -l "$state/postgres.log" start
    fi
}
case "${1:-start}" in
    init|start|recover|upgrade-access|upgrade-recruiting|stop-db|worker) ;;
    *) echo "Usage: bash scripts/vera-local.sh [init|start|recover|upgrade-access|upgrade-recruiting|stop-db|worker]" >&2; exit 2 ;;
esac
if [[ ${1:-} == stop-db ]]; then
    pg_ctl stop -m fast
    exit
fi
if [[ ${1:-} == init ]]; then
    if [[ -e "$PGDATA" || -e "$state/admin" ]]; then
        echo "Local database already exists. Refusing to overwrite." >&2
        exit 1
    fi
    for secret in admin app operator migration session rate; do
        openssl rand -hex 32 > "$state/$secret"
    done
    initdb -E UTF8 --no-locale -U postgres --pwfile="$state/admin" -A scram-sha-256
    start_database
    export PGPASSWORD="$(cat "$state/admin")"
    createdb vera_dev
    psql -q -v ON_ERROR_STOP=1 -f scripts/dba_bootstrap_b02.sql
    psql -q -v ON_ERROR_STOP=1 <<SQL
ALTER ROLE vera_app PASSWORD '$(cat "$state/app")';
ALTER ROLE vera_operator PASSWORD '$(cat "$state/operator")';
ALTER ROLE vera_migrator PASSWORD '$(cat "$state/migration")';
SQL
    export DATABASE_MIGRATION_URL="postgresql+psycopg://vera_migrator:$(cat "$state/migration")@$PGHOST:$PGPORT/vera_dev"
    "$python_bin" -m alembic -x target=dev upgrade 0001_initial_schema
    psql -q -v ON_ERROR_STOP=1 -f scripts/dba_security_functions_b02.sql -f scripts/dba_bootstrap_b04_pgvector.sql
    "$python_bin" -m alembic -x target=dev upgrade head
    "$python_bin" -m alembic -c alembic-registration.ini -x target=dev -x confirm_db=vera_dev upgrade head
    PGOPTIONS="-c vera.registration_allow_db=vera_dev -c vera.onboarding_allow_db=vera_dev" \
        psql -q -v ON_ERROR_STOP=1 -f scripts/dba_basic_registration_security.sql -f scripts/dba_workspace_onboarding.sql -f scripts/dba_workspace_invitations.sql
    PGPASSWORD="$(cat "$state/admin")" PGOPTIONS="-c vera.recruiting_allow_db=vera_dev" \
        psql -X -v ON_ERROR_STOP=1 -f scripts/dba_recruiting.sql
    PGOPTIONS="-c vera.recovery_allow_db=vera_dev" psql -X -v ON_ERROR_STOP=1 -f scripts/dba_recovery.sql
    touch "$state/ready"
    exit
fi
[[ -f "$state/ready" ]] || { echo "Run bash scripts/vera-local.sh init first." >&2; exit 1; }
start_database
if [[ ${1:-} == recover ]]; then
    shift
    export DATABASE_ADMIN_URL="postgresql+psycopg://vera_operator:$(cat "$state/operator")@$PGHOST:$PGPORT/vera_dev"
    exec "$python_bin" -m scripts.issue_recovery "$@"
fi
if [[ ${1:-} == upgrade-recruiting ]]; then
    PGPASSWORD="$(cat "$state/admin")" PGOPTIONS="-c vera.recruiting_allow_db=vera_dev" \
        psql -X -v ON_ERROR_STOP=1 -f scripts/dba_recruiting.sql
    exit
fi
if [[ ${1:-} == upgrade-access ]]; then
    PGPASSWORD="$(cat "$state/admin")" PGOPTIONS="-c vera.onboarding_allow_db=vera_dev -c vera.recovery_allow_db=vera_dev" \
        psql -X -v ON_ERROR_STOP=1 -f scripts/dba_workspace_onboarding.sql -f scripts/dba_workspace_invitations.sql -f scripts/dba_recovery.sql
    exit
fi
export DATABASE_URL="postgresql+psycopg://vera_app:$(cat "$state/app")@$PGHOST:$PGPORT/vera_dev"
export SESSION_SECRET_KEY="$(cat "$state/session")" RATE_LIMIT_HMAC_KEY="$(cat "$state/rate")"
export VERA_UPLOAD_ROOT="$state/uploads"
mkdir -p "$VERA_UPLOAD_ROOT" "$state/sources"
export SESSION_COOKIE_SECURE=false VERA_WORKSPACE_REQUESTS=true VERA_SOURCE_STORAGE_ROOT="$state/sources"
export DATABASE_ADMIN_URL='' DATABASE_MIGRATION_URL='' FLASK_DEBUG=0
if [[ ${1:-} == worker ]]; then
    shift
    exec "$python_bin" -m scripts.run_evaluation_worker "$@"
fi
DATABASE_ADMIN_URL="postgresql+psycopg://vera_operator:$(cat "$state/operator")@$PGHOST:$PGPORT/vera_dev" \
    "$python_bin" -m scripts.run_workspace_requests &
worker=$!
trap 'kill "$worker" 2>/dev/null || true' EXIT
"$python_bin" -m flask --app frontend.web_app run --host 127.0.0.1 --port "$web_port" --no-reload
