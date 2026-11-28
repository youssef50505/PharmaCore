# Desktop security and first-run (L14)

Everything here is in `desktop/src`. Related: [Desktop guide](desktop-guide.md), [First-run checklist](first-run-checklist.md).

## Electron security model

| Control | Where | What it does |
| :--- | :--- | :--- |
| `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true` | `window/windowManager.ts` | The page cannot reach Node. The preload is bundled by `scripts/bundle-preload.mjs` (esbuild) because a sandboxed preload may only `require('electron')`. |
| CSP | `security/csp.ts`, `server/loopback.ts` | The app is served with a strict CSP header (`script-src 'self'`, `connect-src 'self'`, no frames, no objects). Local pages (splash, wizard, error) pin their one inline script by hash in a `<meta>`. After editing a page's script run `node scripts/csp-hashes.mjs`; `tests/security.test.ts` fails if a hash is stale. |
| Navigation | `security/navigation.ts`, `security/install.ts` | The window may only be on `127.0.0.1:<loopback port>` or an HTML page in `assets/`. `window.open` is denied. Only `https://wa.me` and `https://api.whatsapp.com` open in the system browser. `<webview>` is blocked. |
| Network | `security/install.ts` | Requests from the app session to anything but the loopback server and local files are cancelled. |
| Permissions | `security/install.ts` | Every permission request and check (camera, mic, geolocation, notifications, clipboard...) is denied. The app needs none. |
| IPC | `ipc/guard.ts`, `ipc/validators.ts`, `ipc/senders.ts` | Each handler checks the sending frame (top-level frame of our own page only) and validates its arguments (types, ranges, paths, URLs). Setup channels accept only the wizard page. Refusals are logged. |
| DevTools | `window/menu.ts` | Available in development builds only. |

Not done: Electron fuses (`runAsNode` off etc.) in `electron-builder.config.cjs`. It needs a packaged Windows build to verify, so it is left for the release pass.

## First-run setup wizard

Shown on a packaged install with no config and no database (`setup/firstRun.ts`). A reinstall that finds data is marked as set up and never sees it. Steps: mode (local or LAN, with discovery and a connection test), owner account (skipped for an existing database or a LAN terminal), backup folder and schedule, printer with test receipt and calibration slip, finish. The owner is created through the engine's one-time `/api/setup/bootstrap`; the password is not stored or logged. Engine backups are switched on through `/api/settings` because the go-live check looks for `backup_auto_enabled`.

Switches: `PHARMACORE_FORCE_SETUP_WIZARD=1` shows it, `PHARMACORE_SKIP_SETUP_WIZARD=1` skips it. A run that was closed half way is offered again.

## Engine error screen

When the engine does not start, the window shows `assets/engine-error.html` instead of the splash. It reads the failure from the engine status (`sidecar/failure.ts`) and shows a plain bilingual cause and steps. Kinds: schema out of date, database newer than the app, port in use, config refused, engine missing, database unreachable, crashed, upgrade blocked, unknown. Buttons: Safe upgrade (only when it can help), Try again, backups folder, logs, technical details.

Note: the schema guard's own message names `python -m app.safe_upgrade`; the module is `app.modules.platform.safe_upgrade`. The shell runs it for you.

## Scheduled local backups

`backup/scheduler.ts` runs inside the desktop shell, so it works even when the engine does not start. Default: every 12 hours, keep 14, plus one on exit. Each copy is a `VACUUM INTO` snapshot, checked, then proven by a **restore test** (copy to a temp folder, open it, read the core tables). A copy that fails is deleted and counted as a failure; after two failures in a row, or a day without a good one, a notification appears. Retention deletes only routine `pharmacore_backup_*.db` files and never the last one. It does nothing for a LAN terminal, PostgreSQL, or when `PHARMACORE_BACKUP_KEY` is set (the engine makes the encrypted backups then). Status is kept in `backup-status.json` and shown by `getBackupStatus`. Tools menu: Back Up Now.

## Checks

`npm run build`, `npx vitest run` (206 tests), `npx tsc --noEmit`, and under `xvfb-run`: `e2e/desktop-app.spec.mjs` (20 screens, 0 console errors with the CSP on), `e2e/setup-wizard.spec.mjs` (wizard to owner login, blocked remote navigation, error screen), `e2e/upgrade-drill.mjs`, `e2e/resilience.spec.mjs`.
