@echo off
echo Starting PharmaCore Pharmacy Management System...
start "PharmaCore API (8000)" cmd /k "cd /d %~dp0backend && python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"
start "PharmaCore UI (5173)" cmd /k "cd /d %~dp0frontend && npm.cmd run dev"
echo Opening http://localhost:5173 in 4 seconds...
timeout /t 4 /nobreak > nul
start http://localhost:5173
