@echo off
setlocal EnableExtensions

set "ROOT=%~dp0"
set "VENV_PY=%ROOT%backend\.venv\Scripts\python.exe"
set "FRONTEND_DIST=%ROOT%frontend\dist\index.html"
set "DESKTOP_MODULES=%ROOT%desktop\node_modules"

echo ============================================================
echo   PharmaCore ERP Desktop (Electron) - Developer Launcher
echo ============================================================
echo.

REM 1. Verify Node.js / npm is installed
where npm.cmd >nul 2>&1
if errorlevel 1 (
  echo [ERROR] npm.cmd was not found on PATH.
  echo         Please install Node.js 22 LTS from https://nodejs.org/ and reopen this terminal.
  echo.
  pause
  exit /b 1
)

REM 2. Verify backend Python virtual environment exists
if not exist "%VENV_PY%" (
  echo [ERROR] Backend Python virtual environment not found:
  echo         %VENV_PY%
  echo.
  echo Run these commands once to set up the backend environment:
  echo   cd /d "%ROOT%backend"
  echo   python -m venv .venv
  echo   .venv\Scripts\activate
  echo   pip install -r requirements.txt
  echo.
  echo Note: End-user pharmacy PCs should install PharmaCore-ERP-Setup.exe instead
  echo       ^(zero Python or Node.js required^).
  echo.
  pause
  exit /b 1
)

REM 3. Ensure frontend production bundle exists
if not exist "%FRONTEND_DIST%" (
  echo [1/3] Frontend bundle missing - building frontend\dist...
  pushd "%ROOT%frontend"
  if not exist "%ROOT%frontend\node_modules" (
    echo       Installing frontend dependencies ^(npm.cmd ci^)...
    call npm.cmd ci
    if errorlevel 1 (
      echo [ERROR] Failed to install frontend dependencies.
      popd
      pause
      exit /b 1
    )
  )
  call npm.cmd run build
  if errorlevel 1 (
    echo [ERROR] Frontend build failed. Fix the errors above and retry.
    popd
    pause
    exit /b 1
  )
  popd
) else (
  echo [1/3] Frontend bundle found: frontend\dist\index.html
)

REM 4. Ensure desktop dependencies are installed
if not exist "%DESKTOP_MODULES%" (
  echo [2/3] Desktop node_modules missing - running npm.cmd install...
  pushd "%ROOT%desktop"
  call npm.cmd install
  if errorlevel 1 (
    echo [ERROR] Failed to install desktop dependencies.
    popd
    pause
    exit /b 1
  )
  popd
) else (
  echo [2/3] Desktop dependencies found: desktop\node_modules
)

REM 5. Launch Electron Desktop shell
echo [3/3] Launching PharmaCore ERP Desktop...
pushd "%ROOT%desktop"
call npm.cmd start
set "EXIT_CODE=%ERRORLEVEL%"
popd

if not "%EXIT_CODE%"=="0" (
  echo.
  echo [ERROR] PharmaCore Desktop exited with code %EXIT_CODE%.
  pause
  exit /b %EXIT_CODE%
)

endlocal
exit /b 0
