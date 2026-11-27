#!/usr/bin/env bash
# verify.sh - one-command local merge gates for PharmaCore.
#
# Runs the same gates documented in docs/TESTING.md and prints a summary:
#   1. backend pytest, one file per process (sqlite, default)
#   2. backend full suite on PostgreSQL, only when PHARMACORE_TEST_PG is set
#   3. frontend: tsc --noEmit, vitest run, vite build
#   4. smoke e2e (Playwright, fresh throwaway sqlite db, CI=true)
#   5. visual regression baselines (e2e/visual.spec.ts, Arabic RTL snapshots)
#
# Usage:
#   ./scripts/verify.sh              # all gates
#   ./scripts/verify.sh --skip-e2e   # skip the Playwright gate
#   PHARMACORE_TEST_PG=postgresql+psycopg2://user@host:5432/scratch_db ./scripts/verify.sh
#
# Exit code: 0 when every gate passed, 1 otherwise.

set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
LOGDIR=$(mktemp -d /tmp/verify-logs.XXXXXX)
SKIP_E2E=0
[ "${1:-}" = "--skip-e2e" ] && SKIP_E2E=1

declare -a NAMES STATUS
pass=0
gate() {  # gate <name> <logfile> <cmd...>
  local name=$1 log=$2; shift 2
  echo "==> $name"
  local start=$SECONDS
  if "$@" > "$LOGDIR/$log" 2>&1; then
    echo "    PASS ($((SECONDS - start))s)  log: $LOGDIR/$log"
    NAMES+=("$name"); STATUS+=("PASS")
  else
    echo "    FAIL ($((SECONDS - start))s)  log: $LOGDIR/$log"
    tail -5 "$LOGDIR/$log" | sed 's/^/        /'
    NAMES+=("$name"); STATUS+=("FAIL"); pass=1
  fi
}

# 1. backend, sqlite, one file per process
gate "backend pytest (sqlite, per file)" backend.log bash -c '
  set -u; cd "'"$ROOT"'/backend"; fail=0
  for f in tests/test_*.py; do
    python -m pytest "$f" -q > /tmp/verify-one.log 2>&1 || { echo "FAIL $f"; tail -3 /tmp/verify-one.log; fail=1; }
  done
  exit $fail'

# 2. backend on PostgreSQL (opt-in)
if [ -n "${PHARMACORE_TEST_PG:-}" ]; then
  gate "backend pytest (PostgreSQL, full suite)" backend-pg.log \
    bash -c 'cd "'"$ROOT"'/backend" && PHARMACORE_TEST_PG="'"$PHARMACORE_TEST_PG"'" python -m pytest tests -q'
else
  echo "==> backend pytest (PostgreSQL, full suite)"
  echo "    SKIP (set PHARMACORE_TEST_PG to a scratch database to enable)"
  NAMES+=("backend pytest (PostgreSQL)"); STATUS+=("SKIP")
fi

# 3. frontend
gate "frontend tsc --noEmit" tsc.log      bash -c 'cd "'"$ROOT"'/frontend" && npx tsc --noEmit'
gate "frontend vitest"      vitest.log   bash -c 'cd "'"$ROOT"'/frontend" && npx vitest run'
gate "frontend build"       build.log    bash -c 'cd "'"$ROOT"'/frontend" && npm run build'
gate "bundle size budget"   budget.log   bash -c 'cd "'"$ROOT"'" && node scripts/check-bundle-budget.mjs'

# 4. smoke e2e
if [ "$SKIP_E2E" = 0 ]; then
  E2E_DB=$(mktemp -u /tmp/verify-e2e-XXXXXX.db)
  gate "e2e smoke + Arabic flow (Playwright)" e2e.log bash -c '
    cd "'"$ROOT"'/frontend"
    rm -f "'"$E2E_DB"'"
    CI=true E2E_DATABASE_URL="sqlite:///'"$E2E_DB"'" npx playwright test e2e/smoke.spec.ts e2e/arabic.spec.ts e2e/a11y.spec.ts
    rc=$?; rm -f "'"$E2E_DB"'"; exit $rc'
  E2E_DB2=$(mktemp -u /tmp/verify-e2e-visual-XXXXXX.db)
  gate "e2e visual regression (Playwright)" visual.log bash -c '
    cd "'"$ROOT"'/frontend"
    rm -f "'"$E2E_DB2"'"
    CI=true E2E_DATABASE_URL="sqlite:///'"$E2E_DB2"'" npx playwright test e2e/visual.spec.ts
    rc=$?; rm -f "'"$E2E_DB2"'"; exit $rc'
else
  echo "==> e2e smoke + Arabic flow (Playwright)"
  echo "    SKIP (--skip-e2e)"
  NAMES+=("e2e smoke + Arabic flow (Playwright)"); STATUS+=("SKIP")
fi

echo
echo "================ verify summary ================"
for i in "${!NAMES[@]}"; do printf "%-42s %s\n" "${NAMES[$i]}" "${STATUS[$i]}"; done
if [ $pass = 0 ]; then echo "ALL GATES PASSED"; else echo "SOME GATES FAILED - see logs in $LOGDIR"; fi
exit $pass
