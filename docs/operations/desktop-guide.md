# PharmaCore ERP — Commercial Desktop & Hardware Operations Guide

This guide covers the architecture, standalone packaging, dual Local/LAN deployment modes, pharmacy POS hardware setup, and day-to-day operational safety of **PharmaCore ERP Desktop** on Windows.

> Security model, first-run wizard, engine error screen and scheduled backups: [Desktop security and first-run](desktop-security.md).

> Related docs: [Architecture overview](../architecture/overview.md) · [Docker / PostgreSQL deployment](../deployment-docker.md) · [Restore drill](../restore-drill.md) · [Migrations (Alembic)](../migrations.md) · [Diagnostics bundle](diagnostics-bundle.md) · [System health](system-health.md) · [Running the gates](../TESTING.md)

---

## 1. Modular Desktop Architecture

The Electron main process under `desktop/src/` is organized into focused single-responsibility modules wired together through a typed preload bridge (`desktop/src/preload.ts`, exposed to the renderer as `window.pharmacoreDesktop` with `contextIsolation: true` and `nodeIntegration: false`):

| Module | Path | Responsibility |
| :--- | :--- | :--- |
| **Config** | `desktop/src/config` | Loads and validates `%APPDATA%\PharmaCore ERP\desktop-config.json` (`mode`, `lanServerUrl`, `localPort`, `databaseUrl`, `printerName`, `silentPrint`, `paperWidthMm`, updater settings), creates persistent `data/`, `backups/`, and `logs/` directories, and generates the `0600` JWT `.secret_key`. |
| **Logging** | `desktop/src/logging` | Size-capped rotating log writer capturing both Electron main-process events and backend sidecar stdout/stderr streams under `%APPDATA%\PharmaCore ERP\logs\`. |
| **Sidecar** | `desktop/src/sidecar` | Launches and supervises the bundled PyInstaller `pharmacore-engine.exe` (or `backend/.venv` Uvicorn in dev mode), runs `--safe-upgrade` pre-flight migrations, polls `/api/health`, runs the crash watchdog with bounded restart backoff, and performs clean shutdown (`SIGTERM` + Windows process-tree cleanup). |
| **Server** | `desktop/src/server` | Loopback HTTP server (`127.0.0.1:18421`, with ephemeral fallback) serving the compiled React SPA (`frontend/dist`) and reverse-proxying `/api/*`, `/openapi.json`, and `/docs` to either the local sidecar or the configured LAN server, plus LAN server auto-discovery probes. |
| **Hardware** | `desktop/src/hardware` | Native pharmacy peripheral bridge: Windows printer discovery, silent 80mm / 58mm thermal receipt printing, test receipt printing, and raw ESC/POS cash drawer kick (`ESC p 0 25 250`). |
| **Backup** | `desktop/src/backup` | Local snapshot coordination, one-click **USB Backup Export** with integrity verification, and Explorer shortcuts to `backups/`, `logs/`, and `data/`. |
| **Updater** | `desktop/src/updater` | Differential auto-update client consuming `latest.yml` + `.blockmap` release metadata, downloading updates in the background, and installing cleanly on quit. |
| **Window** | `desktop/src/window` | Single-instance lock (`requestSingleInstanceLock`), bilingual Arabic/English startup splash screen, main `BrowserWindow` lifecycle, minimize-to-tray, and System Tray quick actions. |
| **IPC** | `desktop/src/ipc` | Registers all `ipcMain.handle('pharmacore:*', ...)` channels consumed by `preload.ts` and the React Desktop Settings control center. |

```mermaid
flowchart LR
    subgraph Shell["Electron Desktop Shell (desktop/src)"]
        WIN["window + tray"]
        PRE["preload.ts (contextBridge)"]
        IPC["ipc handlers"]
        CFG["config (%APPDATA%)"]
        LOG["logging (rotating)"]
        SRV["server (127.0.0.1:18421 SPA + /api proxy)"]
        SIDE["sidecar (watchdog + --safe-upgrade)"]
        HW["hardware (thermal print + ESC/POS kick)"]
        BKP["backup (local + USB export)"]
        UPD["updater (latest.yml + .blockmap)"]
    end

    subgraph Runtime["Backend Engine & Storage"]
        PY["pharmacore-engine.exe (PyInstaller FastAPI)"]
        SQLITE[("SQLite WAL (%APPDATA%/data)")]
        LAN["LAN Pharmacy Server (FastAPI + PostgreSQL 16)"]
    end

    subgraph Peripherals["Pharmacy Counter Hardware"]
        PRN["80mm / 58mm Thermal Printer"]
        DRW["RJ11 Cash Drawer (24V DK)"]
        SCN["GS1 2D Barcode Scanner (USB HID)"]
    end

    SCN -- "Keyboard Wedge" --> WIN
    WIN --> PRE --> IPC
    IPC --> CFG
    IPC --> HW --> PRN --> DRW
    IPC --> BKP
    IPC --> UPD
    WIN -- "loads SPA" --> SRV
    SRV -- "Local Mode" --> PY
    SRV -- "LAN Mode" --> LAN
    SIDE -- "supervises" --> PY
    SIDE --> LOG
    PY --> SQLITE
```

---

## 2. Standalone Commercial Installer Packaging (Zero Python / Zero Node.js)

End-user pharmacy PCs install a **single self-contained Windows NSIS installer** (`PharmaCore-ERP-Setup-<version>.exe`). Customer machines require **zero Python installation, zero Node.js installation, and zero internet access** after installation.

### How the Installer Is Built

1. **Freeze the FastAPI Backend (`PyInstaller`)**:
   - `backend/requirements-build.txt` pins `pyinstaller==6.22.3` alongside `backend/requirements.txt`.
   - `node desktop/scripts/build-sidecar.mjs` invokes `pyinstaller --noconfirm --clean backend/pharmacore_engine.spec --distpath desktop/sidecar-dist` to package Python 3.13, FastAPI, Uvicorn, SQLAlchemy, Alembic migrations, ReportLab, OpenPyXL, Cryptography, and Arabic RTL shaping libraries into `desktop/sidecar-dist/pharmacore-engine/pharmacore-engine.exe`.
   - Build artifacts (`desktop/sidecar-dist/` and `backend/build/`) are ignored by `.gitignore`.
2. **Smoke-Test the Frozen Binary**:
   ```powershell
   desktop\sidecar-dist\pharmacore-engine\pharmacore-engine.exe --health-check
   ```
   Verifies imports, Alembic metadata, and runtime readiness before Electron packaging begins.
3. **Build Frontend & Enforce Bundle Budget**:
   ```powershell
   cd frontend
   npm ci
   npm run build
   node ..\scripts\check-bundle-budget.mjs
   ```
   Enforces the gzipped JS thresholds (entry <= 110 KB, largest chunk <= 130 KB, first load <= 160 KB, total <= 415 KB, setup chunk <= 25 KB outside the total).
4. **Compile, Test & Package Electron NSIS Installer**:
   ```powershell
   cd desktop
   npm ci
   npm run ensure:electron
   npm run build
   npm test
   npm run dist:win
   ```
   Outputs to `desktop/release/`:
   - `PharmaCore-ERP-Setup-<version>.exe` (NSIS x64 commercial installer with Desktop & Start Menu shortcuts and custom install directory support)
   - `PharmaCore-ERP-Setup-<version>.exe.blockmap` (differential auto-update map)
   - `latest.yml` (auto-update release manifest, when publisher metadata is configured)

### Automated CI/CD Release & Local Dev Launch

- **GitHub Actions Commercial Build**: Pushing a version tag (`git tag v2.0.0 && git push origin v2.0.0`) or triggering **Run workflow** runs [`.github/workflows/desktop-release.yml`](../../.github/workflows/desktop-release.yml) on `windows-latest`, executes all four stages above, prints SHA-256 checksums, and uploads `pharmacore-desktop-windows-x64`.
- **Developer Launch on Windows**: Double-click [`start-desktop.bat`](../../start-desktop.bat) from the repo root. It validates `backend\.venv\Scripts\python.exe`, auto-builds `frontend\dist` if missing, installs `desktop\node_modules` if missing, and launches Electron.
- **Full Windows Quality Gate**: Run [`scripts/verify.ps1`](../../scripts/verify.ps1) before cutting any release:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\verify.ps1
  ```

---

## 3. Dual Deployment Modes: Local Mode vs. LAN Multi-POS Mode

PharmaCore Desktop supports both single-computer pharmacies and multi-counter LAN pharmacies from the same installer. Switch modes anytime in **Desktop Settings** (restarts or stops the local sidecar automatically).

| Feature | Local Mode (Single-PC Standalone) | LAN Multi-POS Mode (Multi-Counter Pharmacy) |
| :--- | :--- | :--- |
| **Best for** | 1 POS computer (or owner back-office laptop) | 2 to 15+ simultaneous POS counters in one pharmacy |
| **Backend process** | Bundled `pharmacore-engine.exe` on `127.0.0.1:18420` | Dedicated Pharmacy Server PC running FastAPI (`WEB_CONCURRENCY >= 2`) |
| **Database engine** | SQLite WAL (or optional local PostgreSQL 16 via `databaseUrl`) | PostgreSQL 16 (`SELECT FOR UPDATE`, `pg_advisory_xact_lock`, `pg_trgm` GIN indexes) |
| **Network dependency** | None (100% offline loopback) | Local Wi-Fi / Ethernet LAN only (no cloud/internet required) |
| **Data isolation** | `%APPDATA%\PharmaCore ERP\data\pharmacore.db` | Centralized PostgreSQL 16 volume on server PC |

### Local Mode Data Layout (`%APPDATA%\PharmaCore ERP\`)

All pharmacy data lives in the Windows user profile outside the program install directory (`%LOCALAPPDATA%\Programs\PharmaCore ERP`), so uninstalling or upgrading the application never deletes pharmacy records:

```text
%APPDATA%\PharmaCore ERP\
├── desktop-config.json      # Mode (local/lan), port, printer, paper width, auto-update settings
├── data\
│   ├── pharmacore.db        # SQLite database (WAL mode, synchronous=FULL, 64 MB cache, FK on)
│   ├── pharmacore.db-wal    # Write-Ahead Log (do not copy raw while running; use Backups)
│   └── .secret_key          # Auto-generated 48-byte base64url JWT signing secret (0600)
├── backups\                 # Scheduled daily snapshots & pre-upgrade safety backups
└── logs\                    # Rotating desktop.log & backend.log archives
```

### Setting Up LAN Multi-POS Mode

1. **Provision the Pharmacy Server PC**:
   - Run `deploy/lan/setup-server.ps1` (see [lan-multi-pos.md](lan-multi-pos.md)), or deploy FastAPI + PostgreSQL 16 on the main pharmacy PC (alternatives: Docker Compose per [Docker deployment](../deployment-docker.md), or native Windows PostgreSQL 16 + FastAPI service).
   - Assign a **static LAN IP** (or router DHCP reservation), e.g., `192.168.1.100`.
   - Allow inbound **TCP port `8000`** in Windows Defender Firewall scoped to the **Private** network profile only (never expose raw port `8000` to Public networks).
   - Ensure Windows Time (NTP) is synchronized across the server and all POS terminals so shift and invoice timestamps match (`PHARMACORE_TZ=Africa/Cairo`; see [env-vars.md](../env-vars.md)).
   - Set the Windows timezone of the server and every POS terminal to the pharmacy's timezone. The backend takes its business day from `PHARMACORE_TZ`, but date pickers and report filters in the app use the terminal's calendar day, so a terminal left on UTC or another zone disagrees with the server for the first two to three hours after local midnight.
2. **Connect Each POS Counter Terminal**:
   - Install `PharmaCore-ERP-Setup-*.exe` on each cashier PC.
   - Open **Desktop Settings -> Connection Mode -> LAN Multi-POS**.
   - Click **Auto-Discover LAN Server** to detect the active PharmaCore server on the local subnet, or enter `http://192.168.1.100:8000` manually.
   - Click **Test Connection** to verify `/api/health` responds `200 OK` and check round-trip latency (target `< 15 ms` on wired LAN).
   - Click **Save** — the terminal stops its local sidecar to conserve memory and proxies all `/api/*` traffic to the pharmacy server.

---

## 4. Pharmacy Counter Hardware Setup

### 4.1 80mm / 58mm Thermal Receipt Printer

Compatible with standard Windows thermal receipt printers (Xprinter XP-80 / Q200, Epson TM-T20 / TM-T88, Star TSP100, Rongta RP80, Bixolon, etc.).

1. **Install the Windows Printer Driver**:
   - Connect the printer via USB (or Ethernet/LAN TCP/IP port) and install the manufacturer's Windows spooler driver.
   - Verify it appears in **Windows Settings -> Bluetooth & devices -> Printers & scanners** and prints a Windows test page cleanly.
2. **Configure in PharmaCore Desktop Settings**:
   - Select your thermal printer from the **Receipt Printer** dropdown (populated via `pharmacore:list-printers`).
   - Choose paper width: **`80mm`** (standard pharmacy receipt) or **`58mm`** (compact counter printer).
   - Toggle **Silent Print** ON — PharmaCore prints directly via Electron's `webContents.print({ silent: true, printBackground: true, margins: { marginType: 'none' } })` with **zero Windows print dialog interruption** during busy counter rushes.
   - Click **Test Print** to print a bilingual Arabic/English verification slip confirming Cairo RTL alignment, QR/barcode sharpness, paper margins, and auto-cutter operation.
   - If Silent Print is turned OFF (or when running in a standard web browser), POS automatically falls back to the standard print dialog.

### 4.2 ESC/POS Cash Drawer Kick (`ESC p 0 25 250`)

Standard pharmacy cash drawers connect to the thermal receipt printer rather than directly to the PC:

1. **Physical Wiring**:
   - Plug the cash drawer's **RJ11 / RJ12 cable** into the **DK (Drawer Kick / Cash Drawer)** port on the back of the thermal receipt printer (24V DC solenoid). Do **not** plug it into an Ethernet/LAN port.
   - Turn the physical key switch on the front of the cash drawer to the **Auto / Online (vertical)** position (not Manual Locked).
2. **ESC/POS Command Specification**:
   - `desktop/src/hardware` sends the standard 5-byte ESC/POS drawer kick pulse directly to the configured printer:
     - **Mnemonic**: `ESC p 0 25 250` (`ESC p m t1 t2`)
     - **Hex bytes**: `1B 70 00 19 FA`
     - **Decimal bytes**: `27 112 0 25 250`
     - **Parameters**: `m = 0` (Drawer connector pin 2), `t1 = 25` (50 ms ON pulse = `25 × 2 ms`), `t2 = 250` (500 ms OFF pulse = `250 × 2 ms`).
3. **Testing & Daily Use**:
   - In **Desktop Settings -> Hardware**, click **Test Cash Drawer** to fire the kick pulse immediately.
   - Enable **Auto-Open Drawer on Cash Sale** so completing a cash checkout opens the drawer automatically alongside silent receipt printing.
   - *Tip*: If your printer driver also has a "Kick Drawer Before/After Printing" checkbox enabled in Windows Printing Preferences, disable one of the two so the solenoid is not pulsed twice per sale.

### 4.3 GS1 DataMatrix 2D Barcode Scanner (Keyboard Wedge)

Egyptian and international pharmaceutical packs carry **GS1 DataMatrix 2D** barcodes encoding GTIN, expiry date, batch/lot number, and serial number in a single scan.

1. **Hardware Requirement**:
   - Use a **2D CMOS Area Imager** scanner (USB wired or 2.4 GHz wireless) capable of reading both **GS1 DataMatrix (ECC 200)** and standard 1D **EAN-13 / Code-128** barcodes. Legacy 1D laser scanners cannot read 2D DataMatrix squares.
2. **One-Time Scanner Programming (using the scanner's printed setup manual)**:
   - **Interface mode**: USB HID Keyboard Wedge (plug-and-play, no drivers required).
   - **Terminator suffix**: Enable **Enter (`CR` or `CR+LF`)** so POS immediately adds the scanned medicine or opens batch confirmation.
   - **Keyboard layout / Arabic IME protection**: Set scanner output to **US English keyboard** (or Alt-Keypad/ASCII mode) and verify that scanning while Windows is in Arabic keyboard layout does not scramble Latin AI prefixes or digits.
   - **Group Separator (`GS` / `0x1D`)**: Enable FNC1 / `GS` (`0x1D`) preservation so variable-length fields (`(10)` batch and `(21)` serial) delimit accurately.
3. **GS1 Application Identifiers Parsed Automatically**:
   - **`(01)` GTIN (14 digits)**: Matches the medicine catalog barcode.
   - **`(17)` Expiry Date (`YYMMDD`)**: Cross-checked immediately in POS — expired packs are **blocked automatically** before checkout, and PO Receiving pre-fills the exact batch expiry date.
   - **`(10)` Batch / Lot Number**: Auto-populates batch tracking during PO Receiving and FEFO verification.
   - **`(21)` Serial Number**: Captured for pack traceability and audit logs.

---

### 4.4 Raw ESC/POS Engine (Direct Byte Printing)

The receipt path described in 4.1 renders HTML in a hidden Chromium window and hands it to the Windows driver. That is the right default: Chromium shapes Arabic correctly and the driver handles fonts. Two things it cannot do reliably, however, are controlling the cutter and getting predictable dot geometry on cheap clone printers. `desktop/src/hardware/escpos.ts` therefore adds a pure ESC/POS byte builder, and `desktop/src/hardware/escposEmulator.ts` a matching decoder.

| Module | Responsibility |
| :--- | :--- |
| `hardware/escpos.ts` | `EscPosBuilder` — initialise, code page (Windows-1256 Arabic), alignment, bold, underline, font/size multipliers, text, feeds, full/partial cut, cash-drawer kick, QR code (`GS ( k`, model 2), 1D barcodes (`GS k`, EAN13 / CODE128 / CODE39) and raster bitmaps (`GS v 0`). Also exposes paper geometry: 80mm = 48 font-A columns, 58mm = 32. |
| `hardware/escposEmulator.ts` | `emulateEscPos(bytes)` — decodes a byte stream back into lines (with their alignment, style and code page), cuts, drawer kicks, QR payloads, barcodes, raster blocks and feeds. `validateEscPos` reports lines wider than the paper and unmodelled command bytes. |
| `hardware/printer.ts` | `printRawEscPos(bytes, { deviceName, copies, documentName })` — Windows spooler **RAW** datatype via `winspool.drv` (`OpenPrinter` / `StartDocPrinter` / `WritePrinter`), Linux/macOS via `lp -o raw`. Copies are capped at 10 and the payload is never reinterpreted as text. |

**Why the emulator matters in production:** every printing behaviour is asserted without hardware in `desktop/tests/escpos.test.ts` — Arabic text round-trips through Windows-1256, two-column rows pad to exactly 48 or 32 columns, the cutter fires after the expected line, the drawer pulse is exactly `1B 70 00 19 FA`, and a QR payload survives the four-command `GS ( k` sequence. A pilot printer that misbehaves can be diagnosed by capturing the bytes and running them through the emulator, instead of guessing.

**Arabic code page numbers are firmware-specific.** `CODE_PAGE_WPC1256` (31) matches the Epson TM family; most Xprinter / Rongta / Goojprt clones use 20 (`CODE_PAGE_WPC1256_CLONE`). Check the printer's command manual before switching a site to the raw path, and keep the HTML path as the default for receipts that must render Arabic shaping correctly.


### 4.5 Printer Calibration & Scanner Diagnostics in Desktop Settings

**Calibration.** Paper width alone does not make a receipt fit. The printer panel in *Settings → Desktop* stores a per-terminal calibration profile (`printer-calibration.json` in the app's user-data folder) holding the four measured gutters, a left-edge dot offset, the Arabic code page and whether receipts print as raw ESC/POS:

1. Click **Print calibration slip**. The slip carries a millimetre ruler, a 20mm reference square, an edge frame, alignment marks and an Arabic/English sample.
2. Measure the blank band on each side with a ruler and enter them as the left and right margins (0-15mm each; the printable width never drops below 20mm).
3. Print again. The right-hand price column must be fully on the paper and no wide blank band may remain.
4. **Save calibration.** POS receipts, test receipts and calibration slips all use the saved gutters; the paper width still comes from the desktop config, so there is only one place to change it.

If the slip drifts sideways across a long receipt, raise the horizontal offset in dots (1/203 inch). Needing more than about 30 dots means the roll is not seated correctly.

**Scanner diagnostics.** The same panel captures HID keyboard-wedge scans in the main process: **Start scanner capture**, scan a pack, **Stop scanner capture**. The captured payload is shown with GTIN, expiry, batch, serial, an expired warning and the parsed warnings, plus a timing verdict from `hardware/scanner.ts` ("Scanner detected … chars/s"). Capture is off by default; while it is on it swallows the keystrokes it buffers, so a scan can never type into the page underneath.

Use it when a scanner "misses packs": the verdict separates a scanner that is too slow, a payload that is not GS1 (missing FNC1/GS1 mode) and a keyboard layout problem (Arabic letters instead of digits, which the parser repairs automatically).

Run [the hardware pilot checklist](hardware-pilot-checklist.md) on every new terminal and keep the signed sheet with the calibration slip.


## 5. Operational Safety, Upgrades & Maintenance

### Auto-Upgrade Safety (`--safe-upgrade`)

Upgrading PharmaCore to a newer release never risks corrupting an existing pharmacy database:

1. On startup in Local Mode, `desktop/src/sidecar` passes `--safe-upgrade` to `pharmacore-engine.exe` before serving HTTP requests.
2. The engine flushes/checkpoints the SQLite WAL file and writes an atomic pre-upgrade snapshot to `%APPDATA%\PharmaCore ERP\backups\pre-upgrade-<timestamp>.db`.
3. Only after the snapshot is verified on disk does Alembic apply pending schema migrations (see [migrations.md](../migrations.md)).
4. If the backup or a migration fails (non-zero exit, spawn failure, or no finish within 10 minutes), the desktop does **not** start the engine on that database. The status becomes `error` with a plain message that names the backup folder and the log file, and the app never retries a blocked upgrade in the background. The pre-upgrade snapshot stays intact for recovery via [Restore drill](../restore-drill.md).

### Crash Watchdog

- `desktop/src/sidecar` continuously monitors the `pharmacore-engine.exe` process lifecycle and `/api/health` readiness.
- If the local backend exits unexpectedly, the watchdog logs the exit code and stderr tail, then automatically restarts the engine using bounded exponential backoff.
- An engine that stays alive but stops answering `/api/health` (3 failed probes, 15 s apart) is terminated (polite stop, then force kill) and restarted by the same watchdog.
- A run that stays healthy for 2 minutes resets the crash counter, so rare crashes weeks apart never add up to a permanent error.
- If something else already answers on the local port at start, the desktop reports the port conflict instead of showing a healthy engine that is not its own.
- If repeated crashes exceed the retry budget within the watchdog window, the supervisor halts auto-restarts (preventing CPU thrashing) and presents a bilingual recovery screen with one-click **Restart Engine**, **Open Logs Folder**, and **Switch to LAN Mode** actions.

### Quit, Tray and Engine Alerts

- Quitting (tray **Quit**, menu, or OS shutdown) waits for the engine to stop before the app exits (10 s limit), so the engine is never killed mid-write or left running as an orphan that holds the database and the port.
- Closing the window only hides it to the tray. If the engine falls into the error state while the window is hidden, a desktop notification says why; clicking it brings the window back. The tray menu also shows the reason on a second line.
- **Restart Engine** from the tray or menu after a failed start reloads the app as soon as the engine is healthy (before, the window stayed on the splash screen).

### Damaged Settings File

`desktop-config.json` is written atomically and the previous good copy is kept as `desktop-config.json.bak`. If the file is ever unreadable, the desktop restores the settings from that copy (so a LAN counter does not silently become a local one with an empty database), renames the damaged file to `desktop-config.json.corrupt-<time>`, and logs what it did. With no earlier copy it uses defaults and logs that. The Backups folder list ignores snapshots that are still being written (`.partial`).

### Rotating Logs & Diagnostics

- All Electron shell logs and FastAPI sidecar logs are written to `%APPDATA%\PharmaCore ERP\logs\` with automatic size-based rotation and bounded archive retention, guaranteeing log files never fill a 24/7 pharmacy PC's disk.
- Open the folder anytime from **System Tray -> Open Logs Folder** or **Desktop Settings -> Diagnostics**.
- When reporting a support issue, export a redacted owner [Diagnostics bundle](diagnostics-bundle.md) from the Security page alongside the latest desktop log file.

### Scheduled Backups & USB Backup Export

- **Automatic Local Snapshots**: Stored in `%APPDATA%\PharmaCore ERP\backups\` (separate from the application install path).
- **One-Click USB Backup Export**: Insert a dedicated pharmacy USB flash drive and click **Export Backup to USB** in Desktop Settings. `desktop/src/backup` copies a consistent database snapshot to the chosen removable drive with a timestamped filename and verifies file integrity after write.
- **Best Practice**: Rotate two labeled USB drives weekly and run a quarterly [Restore drill](../restore-drill.md) so you know your backups restore cleanly before an emergency happens.

### Auto-Update Feed

- Release builds publish `latest.yml` and `.blockmap` metadata alongside `PharmaCore-ERP-Setup-*.exe`.
- `desktop/src/updater` checks the configured update feed on startup (or manually from **Desktop Settings -> Updates**), downloads only changed binary blocks via `.blockmap` in the background, and schedules installation for **app quit / shift end** — it will never force-restart the PC mid-sale or while a cash shift is open.

---

## 6. Quick Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| **"Local engine did not respond within 60s"** | Port `18420` occupied by another app, antivirus quarantined `pharmacore-engine.exe`, or dev `.venv` missing. | Check `%APPDATA%\PharmaCore ERP\logs\backend.log`; add install directory to Windows Defender exclusion if flagged; change `localPort` in `desktop-config.json` if `18420` is busy. |
| **LAN POS terminal shows `502 Backend unreachable`** | Server PC IP changed via DHCP, server stopped, or Windows Firewall blocking TCP `8000`. | Assign static DHCP IP to server PC; open TCP `8000` on Private firewall profile; re-run **Test Connection** in Desktop Settings. |
| **Thermal receipt prints tiny / clipped margins** | Wrong paper width (`80mm` vs `58mm`) or Windows driver default paper size set to A4. | Set Windows Printing Preferences paper size to `80mm × Receipt` (or `58mm`), match width in Desktop Settings, and run **Test Print**. |
| **Cash drawer does not open on cash sale** | Drawer key locked, cable in Ethernet port instead of printer DK port, or printer needs Pin 5 instead of Pin 2. | Verify RJ11 cable is in printer DK port and key is in Auto position; test via **Test Cash Drawer**; check printer manual for 24V power adapter and pin 2/5 assignment. |
| **2D barcode scan outputs Arabic letters or wrong symbols** | Windows keyboard layout set to Arabic while scanner sends raw USB HID keystrokes. | Switch scanner to US English / Alt-Keypad mode per scanner manual, or keep POS input locale on English when scanning raw GS1 strings. |
| **App icon missing after closing window** | Minimize-to-tray kept PharmaCore running in background to protect open shifts. | Click the PharmaCore icon in the Windows System Tray (bottom-right taskbar chevron `^`) to restore, or right-click -> **Quit** to exit completely. |
