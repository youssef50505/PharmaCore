; PharmaCore ERP — Custom NSIS Installer Macros
; Preserves %APPDATA%\PharmaCore ERP (database, backups, logs, config) across upgrades and uninstalls.

!macro customInit
  ; Ensure any stray bundled engine process is stopped cleanly before upgrading binaries
  nsExec::ExecToLog 'taskkill /F /IM pharmacore-engine.exe /T'
!macroend

!macro customInstall
  ; Create user data & backup folders if not already present so permissions are ready
  CreateDirectory "$APPDATA\PharmaCore ERP"
  CreateDirectory "$APPDATA\PharmaCore ERP\data"
  CreateDirectory "$APPDATA\PharmaCore ERP\backups"
  CreateDirectory "$APPDATA\PharmaCore ERP\logs"
!macroend

!macro customUnInstall
  ; Stop sidecar process before removing program files
  nsExec::ExecToLog 'taskkill /F /IM pharmacore-engine.exe /T'
  ; Intentionally preserve "$APPDATA\PharmaCore ERP" (pharmacy database, backups, and audit logs).
  ; Never RMDir /r "$APPDATA\PharmaCore ERP" on uninstall.
  DetailPrint "PharmaCore ERP user data and backups preserved at $APPDATA\PharmaCore ERP"
!macroend
