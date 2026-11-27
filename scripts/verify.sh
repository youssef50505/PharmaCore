#!/usr/bin/env bash
# verify.sh - one-command local merge gates for PharmaCore.
#
# Runs the same gates documented in docs/TESTING.md and prints a summary:
#   1. backend pytest, one file per process (sqlite, default)
#   2. backend full suite on PostgreSQL, only when PHARMACORE_TEST_PG is set
#   3. frontend: tsc --noEmit, vitest run, vite build, bundle budget
#   4. smoke e2e (Playwright, fresh throwaway sqlite db, CI=true)
#   5. visual regression baselines (e2e/visual.spec.ts, Arabic RTL snapshots)
#
# Usage:
#   ./scripts/verify.sh              # all gates
#   ./scripts/verify.sh --skip-e2e   # skip the Playwright gates
#   PHARMACORE_TEST_PG=postgresql+psycopg2://user@host:5432/scratch_db ./scripts/verify.sh
#
# Exit code: 0 when every gate passed, 1 otherwise.

set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
LOGDIR=$(mktemp -d /tmp/verify-logs.XXXXXX)
SKIP_E2E=0
[ "${1:-}" = "--skip-e2e" ] && SKIP_E2E=1

NAMES=()
STATUS=()
failed=0

record() { NAMES+=("$1"); STATUS+=("$2"); }

# gate <name> <logfile> <command...>: the command runs in a subshell, so a cd inside it cannot leak.
gate() {
  local name=$1 log=$2
  shift 2
  echo "==> $name"
  local start=$SECONDS
  if ( "$@" ) > "$LOGDIR/$log" 2>&1; then
    echo "    PASS ($((SECONDS - start))s)  log: $LOGDIR/$log"
    record "$name" PASS
  else
    echo "    FAIL ($((SECONDS - start))s)  log: $LOGDIR/$log"
    tail -5 "$LOGDIR/$log" | sed 's/^/        /'
    record "$name" FAIL
    failed=1
  fi
}

skip() {  # skip <name> <reason>
  echo "==> $1"
  echo "    SKIP ($2)"
  record "$1" SKIP
}

backend_sqlite() {
  cd "$ROOT/backend" || return 1
  local fail=0 f
  for f in tests/test_*.py; do
    if ! python -m pytest "$f" -q > /tmp/verify-one.log 2>&1; then
      echo "FAIL $f"
      tail -3 /tmp/verify-one.log
      fail=1
    fi
  done
  return $fail
}

backend_postgres() {
  cd "$ROOT/backend" || return 1
  PHARMACORE_TEST_PG="$PHARMACORE_TEST_PG" python -m pytest tests -q
}

frontend_tsc()    { cd "$ROOT/frontend" || return 1; npx tsc --noEmit; }
frontend_vitest() { cd "$ROOT/frontend" || return 1; npx vitest run; }
frontend_build()  { cd "$ROOT/frontend" || return 1; npm run build; }
bundle_budget()   { cd "$ROOT" || return 1; node scripts/check-bundle-budget.mjs; }

# e2e <db path> <spec...>: a fresh throwaway database per run, CI=true like CI itself.
e2e() {
  local db=$1
  shift
  cd "$ROOT/frontend" || return 1
  rm -f "$db"
  CI=true E2E_DATABASE_URL="sqlite:///$db" npx playwright test "$@"
  local rc=$?
  rm -f "$db"
  return $rc
}

e2e_smoke()  { e2e "$(mktemp -u /tmp/verify-e2e-XXXXXX.db)" e2e/smoke.spec.ts e2e/arabic.spec.ts e2e/a11y.spec.ts; }
e2e_visual() { e2e "$(mktemp -u /tmp/verify-e2e-visual-XXXXXX.db)" e2e/visual.spec.ts; }

gate "backend pytest (sqlite, per file)" backend.log backend_sqlite
if [ -n "${PHARMACORE_TEST_PG:-}" ]; then
  gate "backend pytest (PostgreSQL, full suite)" backend-pg.log backend_postgres
else
  skip "backend pytest (PostgreSQL, full suite)" "set PHARMACORE_TEST_PG to a scratch database to enable"
fi
gate "frontend tsc --noEmit" tsc.log frontend_tsc
gate "frontend vitest" vitest.log frontend_vitest
gate "frontend build" build.log frontend_build
gate "bundle size budget" budget.log bundle_budget
if [ "$SKIP_E2E" = 0 ]; then
  gate "e2e smoke + Arabic flow (Playwright)" e2e.log e2e_smoke
  gate "e2e visual regression (Playwright)" visual.log e2e_visual
else
  skip "e2e smoke + Arabic flow (Playwright)" "--skip-e2e given"
  skip "e2e visual regression (Playwright)" "--skip-e2e given"
fi

echo
echo "================ verify summary ================"
for i in "${!NAMES[@]}"; do printf "%-42s %s\n" "${NAMES[$i]}" "${STATUS[$i]}"; done
if [ $failed = 0 ]; then echo "ALL GATES PASSED"; else echo "SOME GATES FAILED - see logs in $LOGDIR"; fi
exit $failed
