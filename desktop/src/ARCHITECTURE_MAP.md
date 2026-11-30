# Desktop Architecture Map

Electron 35 commercial desktop shell with a bundled PyInstaller FastAPI sidecar engine (`pharmacore_engine.exe` in packaged builds, or `backend/.venv` uvicorn in source/dev runs).

```
desktop/src/
  main.ts                               thin composition root (< 200 lines; guarded by tests/architecture.test.ts)
  preload.ts                            contextBridge IPC surface (uses IPC_CHANNELS only)
  window/                               windowManager.ts, menu.ts, notifier.ts, tray.ts, statusLabels.ts, crashRecovery.ts
  security/                             csp.ts (hash-pinned local pages), install.ts, navigation.ts
  server/                               discovery.ts (LAN), loopback.ts (proxy), serverMonitor.ts, serverUrl.ts
  setup/                                firstRun.ts, provision.ts, startup.ts, wizard.ts, engineApi.ts
  hardware/                             printer.ts, escpos.ts, escposEmulator.ts, scanner.ts, scannerCapture.ts, calibration.ts
  ipc/                                  handlers.ts, senders.ts, validators.ts, guard.ts
  lifecycle/                            lanMonitor.ts, shutdown.ts
  logging/                              logger.ts (rotating file logger)
  backup/                               localBackup.ts, sqliteBackup.ts, scheduler.ts
  config/                               store.ts (atomic config persistence & recovery)
  shared/                               channels.ts (IPC_CHANNELS), types.ts, versionArg.ts
  sidecar/                              manager.ts, health.ts, failure.ts
  updater/                              autoUpdater.ts (version check), installer.ts (download/install), watcher.ts (background check), wire.ts
```

## Responsibility split

- `window/` — BrowserWindow lifecycle, tray icon, application menu, desktop notifications, status labels
- `security/` — Strict CSP (`APP_CSP` + SHA-256 hash-pinned local pages), navigation & external-URL allowlist
- `server/` — Local loopback HTTP server/proxy, LAN server discovery, health monitoring, URL normalization
- `setup/` — First-run setup wizard, local/LAN provisioning, engine bootstrap API calls
- `hardware/` — Silent thermal receipt printing (80mm/58mm), ESC/POS cash drawer kick, GS1 barcode scanner capture, printer calibration
- `ipc/` — Sender-origin guard, strict payload validators, typed IPC handlers
- `lifecycle/` — LAN connectivity monitoring, graceful shutdown (engine + loopback + scheduler)
- `backup/` — Scheduled local SQLite backups and USB export
- `sidecar/` — Backup-before-upgrade (`safe_upgrade`), FastAPI sidecar process supervision, crash backoff & watchdog
- `updater/` — Update feed check (`autoUpdater.ts`), a quiet background check after startup and every few hours (`watcher.ts`, never downloads or restarts), in-app download with progress and restart-to-update (`installer.ts`, electron-updater), and the single wiring point for the feed (`wire.ts`). Builds are unsigned for now, so Windows SmartScreen warns on the first install
