#!/bin/sh
# PharmaCore local update (Linux). Windows: scripts\update.bat
# Order matters: pull the code and dependencies first, then safe_upgrade takes an automatic
# database backup BEFORE running the migrations. If anything fails the script stops and the
# pre-update backup is in backend/backups/ (or the configured backup folder).
set -e
cd "$(dirname "$0")/.."

# backend/.venv is the project standard (Makefile, start.bat); the older names still work.
if [ -x backend/.venv/bin/python ]; then PY="$PWD/backend/.venv/bin/python"
elif [ -x backend/venv/bin/python ]; then PY="$PWD/backend/venv/bin/python"
elif [ -x venv/bin/python ]; then PY="$PWD/venv/bin/python"
else PY=python3; fi

echo "==> Pulling the latest code"
git pull --ff-only

echo "==> Updating backend dependencies"
"$PY" -m pip install -r backend/requirements.txt

echo "==> Updating frontend dependencies"
(cd frontend && npm ci)

echo "==> Backing up the database and applying migrations (safe_upgrade)"
(cd backend && "$PY" -m app.modules.platform.safe_upgrade)

echo ""
echo "Update finished. Restart the app to run the new version (close the app windows and start it again)."
