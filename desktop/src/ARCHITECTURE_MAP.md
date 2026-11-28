# Desktop Architecture Map

Electron + Tauri hybrid shell for the PharmaCore application.

```
src/
  window/                               main-process window management
    windowManager.ts, menu.ts, notifier.ts, tray.ts, statusLabels.ts
  security/                             CSP, install, navigation guards
  server/                               LAN discovery, loopback, server monitoring
  setup/                                first-run wizard, provisioning
  hardware/                             printer, scanner, calibration
  ipc/                                  handlers, senders, validators, guards
  lifecycle/                            app lifecycle, LAN monitoring, shutdown
  logging/                              Electron logger
  backup/                               local backup, sqlite backup, scheduler
  config/                               client store
  shared/                               channels, types, version args
  sidecar/                              failure handling, health check, manager
  updater/                              auto-updater
```

Responsibility split:
- `window/` → App window lifecycle, menus, tray icon, status labels
- `server/` → LAN discovery, loopback, server URL negotiation (stores serve data)
- `setup/` → First-run wizard, provisioning, engine API
- `hardware/` → Printer/scanner hardware access, calibration
- `ipc/` → Inter-process communication guards and handlers
- `backup/` → Local SQLite backup, scheduler, restore
- `sidecar/` → Heartbeat, failure detection, manager
- `updater/` → Auto-updater
