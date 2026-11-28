<<<<<<< HEAD
@echo off
rem PharmaCore local update (Windows). Linux: scripts/update.sh
rem Order matters: pull the code and dependencies first, then safe_upgrade takes an automatic
rem database backup BEFORE running the migrations. On failure the script stops and the
rem pre-update backup is in backend\backups\.
setlocal
cd /d "%~dp0.."

echo ==^> Pulling the latest code
git pull --ff-only
if ERRORLEVEL 1 goto :fail

echo ==^> Updating backend dependencies
python -m pip install -r backend\requirements.txt
if ERRORLEVEL 1 goto :fail

echo ==^> Updating frontend dependencies
pushd frontend && npm ci && popd
if ERRORLEVEL 1 goto :fail

echo ==^> Backing up the database and applying migrations (safe_upgrade)
pushd backend && python -m app.modules.platform.safe_upgrade && popd
if ERRORLEVEL 1 goto :fail

echo.
echo Update finished. Restart the app to run the new version (close the start.bat windows and run it again).
exit /b 0

:fail
echo.
echo UPDATE FAILED. The database was NOT migrated without a backup. Fix the error above and run again.
exit /b 1
=======
@echo off
rem PharmaCore local update (Windows). Linux: scripts/update.sh
rem Order matters: pull the code and dependencies first, then safe_upgrade takes an automatic
rem database backup BEFORE running the migrations. On failure the script stops and the
rem pre-update backup is in backend\backups\.
setlocal
cd /d "%~dp0.."

echo ==^> Pulling the latest code
git pull --ff-only
if ERRORLEVEL 1 goto :fail

echo ==^> Updating backend dependencies
python -m pip install -r backend\requirements.txt
if ERRORLEVEL 1 goto :fail

echo ==^> Updating frontend dependencies
pushd frontend && npm ci && popd
if ERRORLEVEL 1 goto :fail

echo ==^> Backing up the database and applying migrations (safe_upgrade)
pushd backend && python -m app.modules.platform.safe_upgrade && popd
if ERRORLEVEL 1 goto :fail

echo.
echo Update finished. Restart the app to run the new version (close the start.bat windows and run it again).
exit /b 0

:fail
echo.
echo UPDATE FAILED. The database was NOT migrated without a backup. Fix the error above and run again.
exit /b 1
>>>>>>> origin/main
