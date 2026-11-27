@echo off
setlocal
echo Starting PharmaCore Desktop (Electron)...
if not exist "%~dp0frontend\dist\index.html" (
  echo Building frontend bundle for first desktop launch...
  pushd "%~dp0frontend"
  call npm.cmd run build
  popd
)
if not exist "%~dp0desktop\node_modules" (
  echo Installing desktop runtime dependencies...
  pushd "%~dp0desktop"
  call npm.cmd install
  popd
)
pushd "%~dp0desktop"
call npm.cmd start
popd
