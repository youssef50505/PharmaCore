@echo off
echo Starting PharmaCore Pharmacy Management System...
if not defined PHARMACORE_DEMO_DATA set "PHARMACORE_DEMO_DATA=1"
set "PY_EXE=python"
if exist "%~dp0backend\.venv\Scripts\python.exe" (
  set "PY_EXE=%~dp0backend\.venv\Scripts\python.exe"
)
start "PharmaCore API (8000)" cmd /k "cd /d %~dp0backend && "%PY_EXE%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
start "PharmaCore UI (5173)" cmd /k "cd /d %~dp0frontend && npm.cmd run dev"
echo Opening http://localhost:5173 in 4 seconds...
timeout /t 4 /nobreak > nul
start http://localhost:5173
