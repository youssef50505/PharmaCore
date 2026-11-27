#!/usr/bin/env bash
# LAN server PC database setup (Linux/macOS; also the tested reference for setup-server.ps1).
#
#   ./deploy/lan/setup-server.sh --psql /path/psql --port 5432 --env-file /etc/pharmacore/server.env
#
# Needs a running PostgreSQL 16 and a superuser reachable by psql (PGUSER/PGHOST/PGPASSWORD env).
# Creates role+db "pharmacore", enables pg_trgm, writes a 600-mode env file with a generated
# password and secret key. Safe to re-run: keeps the existing password if the env file exists.
set -euo pipefail

PSQL=psql; PORT=5432; HOSTN=127.0.0.1; ENV_FILE=./pharmacore-server.env; WORKERS=4
while [ $# -gt 0 ]; do
  case "$1" in
    --psql) PSQL="$2"; shift 2;;
    --port) PORT="$2"; shift 2;;
    --host) HOSTN="$2"; shift 2;;
    --env-file) ENV_FILE="$2"; shift 2;;
    --workers) WORKERS="$2"; shift 2;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done

rand() { python3 -c "import secrets;print(secrets.token_urlsafe($1))"; }
sql() { "$PSQL" -v ON_ERROR_STOP=1 -h "$HOSTN" -p "$PORT" -d postgres -qtA "$@"; }

if [ -f "$ENV_FILE" ] && grep -q '^DATABASE_URL=' "$ENV_FILE"; then
  echo "env file exists, keeping its credentials: $ENV_FILE"
  DB_PASS=$(sed -n 's#^DATABASE_URL=postgresql://pharmacore:\([^@]*\)@.*#\1#p' "$ENV_FILE")
  SECRET=$(sed -n 's/^PHARMACORE_SECRET_KEY=//p' "$ENV_FILE")
else
  DB_PASS=$(rand 24); SECRET=$(rand 48)
fi

# Role: create or reset to the password we hold. Password goes through stdin, never argv.
printf "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='pharmacore') THEN CREATE ROLE pharmacore LOGIN; END IF; END \$\$;\nALTER ROLE pharmacore PASSWORD '%s';\n" "$DB_PASS" | sql >/dev/null
[ "$(sql -c "SELECT 1 FROM pg_database WHERE datname='pharmacore'")" = "1" ] || sql -c "CREATE DATABASE pharmacore OWNER pharmacore ENCODING 'UTF8'" >/dev/null
"$PSQL" -v ON_ERROR_STOP=1 -h "$HOSTN" -p "$PORT" -d pharmacore -qtA -c "CREATE EXTENSION IF NOT EXISTS pg_trgm" >/dev/null \
  || { echo "pg_trgm missing: install the PostgreSQL contrib package" >&2; exit 1; }

umask 077
mkdir -p "$(dirname "$ENV_FILE")"
cat > "$ENV_FILE" <<ENV
DATABASE_URL=postgresql://pharmacore:${DB_PASS}@${HOSTN}:${PORT}/pharmacore
PHARMACORE_SECRET_KEY=${SECRET}
PHARMACORE_DEMO_DATA=0
PHARMACORE_TZ=Africa/Cairo
WEB_CONCURRENCY=${WORKERS}
ENV
chmod 600 "$ENV_FILE"

PGUSER=pharmacore PGPASSWORD="$DB_PASS" "$PSQL" -h "$HOSTN" -p "$PORT" -d pharmacore -qtA -c "SELECT 'db ok, pg_trgm ' || extversion FROM pg_extension WHERE extname='pg_trgm'" 2>&1 || true
echo "wrote $ENV_FILE (mode 600). Start the API with WEB_CONCURRENCY=$WORKERS bound to 0.0.0.0:8000."
