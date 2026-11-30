#!/usr/bin/env bash
# Deploy smoke: is this PharmaCore stack actually serving?
#
#   ./deploy/smoke.sh [BASE_URL] [ADMIN_PASSWORD]
#
# Defaults: BASE_URL=http://localhost:8080, ADMIN_PASSWORD from PHARMACORE_ADMIN_PASSWORD
# or "admin123" (demo seed). Exits non-zero on the first failed check.
set -euo pipefail

BASE="${1:-http://localhost:8080}"
PASS="${2:-${PHARMACORE_ADMIN_PASSWORD:-admin123}}"
API="$BASE"

fail() { echo "SMOKE-FAIL: $1" >&2; exit 1; }

# 1) health: 200 + database check ok (the body says db=ok; a broken DB answers 503)
health=$(curl -fsS -o /tmp/pc_smoke_health.json -w "%{http_code}" "$API/api/health") || fail "GET /api/health unreachable at $API"
[ "$health" = "200" ] || fail "GET /api/health -> $health (want 200)"
grep -q '"ok"' /tmp/pc_smoke_health.json || fail "/api/health body has no ok status: $(cat /tmp/pc_smoke_health.json)"
echo "ok: /api/health (db reachable)"

# 2) every response carries a request id
rid=$(curl -fsS -o /dev/null -D - "$API/api/health" | grep -i '^x-request-id:' | head -1) || true
[ -n "$rid" ] || echo "warn: no X-Request-ID header (older backend?)"
[ -n "$rid" ] && echo "ok: X-Request-ID present"

# 3) the web UI serves its index page
web=$(curl -fsS -o /tmp/pc_smoke_index.html -w "%{http_code}" "$BASE/") || fail "GET / unreachable"
[ "$web" = "200" ] || fail "GET / -> $web (want 200)"
grep -qi "<div id=\"root\">" /tmp/pc_smoke_index.html || echo "warn: index.html has no #root (dev server proxy?)"
echo "ok: web UI serves"

# 4) login works and returns a token
code=$(curl -sS -o /tmp/pc_smoke_login.json -w "%{http_code}" -X POST "$API/api/auth/login" \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"admin\",\"password\":\"$PASS\"}") || fail "POST /api/auth/login unreachable"
[ "$code" = "200" ] || fail "POST /api/auth/login -> $code (wrong admin password? pass it as arg 2)"
grep -q '"access_token"' /tmp/pc_smoke_login.json || fail "login response has no access_token"
echo "ok: admin login"

# 5) the token actually authenticates
token=$(sed -n 's/.*"access_token":"\([^"]*\)".*/\1/p' /tmp/pc_smoke_login.json)
me=$(curl -fsS -o /dev/null -w "%{http_code}" "$API/api/auth/me" -H "Authorization: Bearer $token") || fail "GET /api/auth/me unreachable"
[ "$me" = "200" ] || fail "GET /api/auth/me -> $me (want 200)"
echo "ok: token authenticates"

# 6) a wrong password is rejected (auth is really on)
bad=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$API/api/auth/login" \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"definitely-wrong"}')
[ "$bad" = "401" ] || fail "wrong password -> $bad (want 401)"
echo "ok: wrong password rejected"

rm -f /tmp/pc_smoke_health.json /tmp/pc_smoke_login.json /tmp/pc_smoke_index.html
echo "SMOKE-OK"
