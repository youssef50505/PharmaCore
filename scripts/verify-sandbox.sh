#!/usr/bin/env bash
# verify-sandbox.sh - run the backend tests in a sandbox whose package index is older than requirements.txt.
#
# The normal loop is `pip install -r backend/requirements-dev.txt` and then `python -m pytest tests`.
# That fails in a sandbox whose index has no fastapi 0.165 / sqlalchemy 2.1 / pillow 13: pip refuses the
# whole file. backend/requirements-sandbox.txt is the substitute set that index can produce, and this
# script installs it into its own virtualenv and runs pytest from it.
#
# A green run here is a weaker claim than CI's: different library versions, and no PostgreSQL, no
# Playwright, no Electron. Say "sandbox: N passed" in the PR, never "the suite passes".
#
# Usage:
#   ./scripts/verify-sandbox.sh --install                 # create the venv and install the sandbox set
#   ./scripts/verify-sandbox.sh                           # run the whole backend suite in the venv
#   ./scripts/verify-sandbox.sh tests/test_health.py -q   # run one file (args go straight to pytest)
#   ./scripts/verify-sandbox.sh tests -q -k attendance    # a keyword slice
#
# Environment:
#   PHARMACORE_SANDBOX_VENV   where the venv lives (default: backend/.sandbox-venv, git-ignored)
#
# Exit code: pytest's own exit code.

set -u
cd "$(dirname "$0")/.." || exit 1
ROOT=$(pwd)
VENV=${PHARMACORE_SANDBOX_VENV:-$ROOT/backend/.sandbox-venv}
PY=$VENV/bin/python
REQ=$ROOT/backend/requirements-sandbox.txt

if [ "${1:-}" = "--install" ]; then
  shift
  echo "==> creating $VENV"
  python3 -m venv "$VENV" || exit 1
  echo "==> installing $REQ"
  "$VENV/bin/pip" install --upgrade pip >/dev/null 2>&1
  "$VENV/bin/pip" install -r "$REQ" || { echo "install failed: the index does not have this set either"; exit 1; }
  echo "==> installed:"
  "$VENV/bin/pip" list 2>/dev/null | grep -Ei '^(fastapi|starlette|sqlalchemy|uvicorn|pillow|reportlab|pytest) ' | sed 's/^/    /'
  [ $# -eq 0 ] && exit 0
fi

if [ ! -x "$PY" ]; then
  echo "no sandbox venv at $VENV - run: ./scripts/verify-sandbox.sh --install" >&2
  exit 2
fi

# Say which library versions this run actually used: the numbers in the report are only meaningful
# next to the versions that produced them.
echo "==> sandbox library versions (backend/requirements-sandbox.txt, not requirements.txt):"
"$PY" - <<'PYEOF'
import importlib
for name in ("fastapi", "starlette", "sqlalchemy", "uvicorn", "pytest"):
    try:
        mod = importlib.import_module(name)
        print(f"    {name} {getattr(mod, '__version__', '?')}")
    except Exception as exc:  # a missing optional import is not a reason to refuse the run
        print(f"    {name} MISSING ({exc})")
PYEOF

cd "$ROOT/backend" || exit 1
if [ $# -eq 0 ]; then
  set -- tests -q -rs
fi
echo "==> pytest $*"
exec "$PY" -m pytest "$@" --timeout="${PHARMACORE_SANDBOX_TEST_TIMEOUT:-120}"
