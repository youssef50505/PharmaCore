# Desktop bench checklist — install, wizard, hardware, auto-update (Windows PC)

Run this once per release candidate on a **real Windows PC** before pilot pharmacies get the
installer. It covers what CI cannot: the SmartScreen path, the first-run wizard by hand, real
printer/drawer/scanner hardware, and the in-app update flow end to end. About 45 minutes plus a
full shift for the soak items.

Tracks issues: #200 (installer publish + auto-update) and #201 (hardware on a real PC).

> Related: [windows-install.md](../windows-install.md) (SmartScreen, Arabic) ·
> [hardware-pilot-checklist.md](hardware-pilot-checklist.md) ·
> [first-run-checklist.md](first-run-checklist.md) ·
> [desktop-release.md](desktop-release.md) (feed mechanics, signing decision) ·
> [desktop-guide.md](desktop-guide.md)

**What CI already proves on every tag** (`.github/workflows/desktop-release.yml`,
`verify-install` job): silent install on a clean Windows runner, bundled engine health check,
app start with `/api/health` on port 18420, silent uninstall, pharmacy data folder preserved. Do
not repeat these by hand; the bench starts where CI stops.

---

## 0. Record the bench

| Field | Value |
| :--- | :--- |
| Installer version under test (e.g. 2.0.10) | |
| Previous installed version (for the upgrade section) | |
| PC (fresh Windows user profile? apps already installed?) | |
| Windows version | |
| Printer / drawer / scanner models | |
| Date and operator | |

## 1. Install (SmartScreen path, unsigned build)

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 1.1 | `PharmaCore-ERP-Setup-<version>.exe` downloaded from the GitHub Release, SHA-256 matches the release notes | `certutil -hashfile <exe> SHA256` | ☐ |
| 1.2 | SmartScreen shows "Windows protected your PC"; **More info → Run anyway** proceeds | Expected while the build is unsigned ([signing decision](desktop-release.md#code-signing-decision-owner)) | ☐ |
| 1.3 | Installer offers to change the install directory (oneClick is off by design) and completes without admin rights | Run the installer as a normal user | ☐ |
| 1.4 | Desktop and Start Menu shortcuts named "PharmaCore ERP" appear | Visual | ☐ |

## 2. First-run wizard

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 2.1 | Wizard appears on first launch: pharmacy name, branch, owner account | [windows-install.md](../windows-install.md) §التثبيت | ☐ |
| 2.2 | No demo accounts and no demo data anywhere | `PHARMACORE_DEMO_DATA=0` is the default; browse the app | ☐ |
| 2.3 | Engine healthy: app reaches the login screen, no sidecar error in the desktop log | `%APPDATA%\PharmaCore ERP\logs` | ☐ |
| 2.4 | Backups folder chosen on a second disk or USB stick, automatic backup on, "نسخ احتياطي الآن" verified | [first-run-checklist.md](first-run-checklist.md) §6 | ☐ |

## 3. Hardware (printer, drawer, scanner)

Run **[hardware-pilot-checklist.md](hardware-pilot-checklist.md) sections 1–3** on this PC and
record the results there (one signed sheet per terminal). Bench-specific additions:

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 3.1 | Print test receipt from the installed app (not a dev run) | Settings → Desktop → Print Test Receipt | ☐ |
| 3.2 | Printing from Electron to the real printer never shows a Windows print dialog mid-sale | POS sale → receipt | ☐ |
| 3.3 | Drawer kick on cash sale, scanner capture with GS1 DataMatrix, expiry blocked at POS | Hardware checklist 2.4, 3.5–3.7 | ☐ |

## 4. Auto-update feed check (against the GitHub Releases config)

The app reads `latest.yml` from
`https://github.com/youssef50505/PharmaCore/releases/latest/download` (default feed; a test pins
the same value in `electron-builder.config.cjs` and `desktop/src/updater/autoUpdater.ts`).
`releases/latest` always points at the newest **final** release and skips pre-releases.

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 4.1 | Feed serves `latest.yml` for the newest final release: version, `files[].url`, `sha512`, `size` all present | `curl -sL https://github.com/youssef50505/PharmaCore/releases/latest/download/latest.yml` | ☐ |
| 4.2 | The exe named in `latest.yml` downloads from the same release | `curl -sI .../releases/latest/download/PharmaCore-ERP-Setup-<version>.exe` → 200/302 | ☐ |
| 4.3 | Settings → Desktop shows the current version; with an older version installed it offers the newer final release | Installed app, update card | ☐ |
| 4.4 | "Download" shows progress, then "Restart and update" appears; nothing downloads or restarts by itself (`autoDownload`/`autoInstallOnAppQuit` are off by design) | Update card | ☐ |
| 4.5 | After restart the app is on the new version and **all pharmacy data is intact** (sales, shifts, medicines) | Settings → Desktop version line; spot-check data | ☐ |
| 4.6 | A local backup was written before the updater quit (`%APPDATA%\PharmaCore ERP\backups`) | File listing | ☐ |

Sandbox dry-runs, all green on 2026-12-02 (re-run any time):

```bash
# 1. Feed chain: default URL -> latest.yml -> exe asset
curl -sL https://github.com/youssef50505/PharmaCore/releases/latest/download/latest.yml
# 2. Unpacked build (no wine needed): config loads, file globs, extraResources, asar entry check
cd desktop && npm run build && npx electron-builder --win --dir --publish never --config electron-builder.config.cjs
# 3. installer.nsh macro syntax (uses the makensis electron-builder already downloaded)
#    stub: !include build/installer.nsh, then !insertmacro customInit / customInstall / customUnInstall
"$HOME/.cache/electron-builder/nsis-*/nsis-*/linux/makensis" -V2 stub.nsi
```

A full `npm run dist:win` on Linux stops at the `elevate.exe` step: the assisted installer
(`oneClick: false`) needs wine, which the sandbox does not have. CI's `build-windows-installer`
job on `windows-latest` is the authoritative NSIS validation and has shipped v2.0.1–v2.0.4.

## 5. Upgrade keeps the database

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 5.1 | Install the **previous** version, create a sale and close a shift | Previous release's exe | ☐ |
| 5.2 | Run the new installer on top; it completes without touching `%APPDATA%\PharmaCore ERP` | `build/installer.nsh` preserves the data folder by design | ☐ |
| 5.3 | First launch migrates cleanly: the pre-update automatic backup exists and the sale/shift from 5.1 are still there | Backups folder; POS history | ☐ |
| 5.4 | Rollback path verified once: reinstalling the old version restores service ([reinstall-old-version.md](../reinstall-old-version.md)) | Only on the bench, never on a live till | ☐ |

## 6. Long-run session soak (45 min)

Run once per release candidate, after sections 1-5 pass. The harness drives the real app
(renderer + Python sidecar) through repeated page navigation, POS cash sales, idle periods and
lock/unlock cycles for 45 minutes, sampling main/renderer/GPU/sidecar RSS, file descriptors and
JS heap / DOM nodes / event listeners every 30 s, then prints a trend table.

From a repo checkout on the bench PC (Linux/macOS, or WSL on the Windows bench machine):

```bash
pip install -r backend/requirements.txt
cd frontend && npm ci && npm run build && cd ..
cd desktop && npm ci && npm run build && npm run ensure:electron
PHARMACORE_SOAK_MINUTES=45 node e2e/soak.mjs
```

On Windows cmd.exe outside WSL: `set PHARMACORE_SOAK_MINUTES=45&& node e2e/soak.mjs`
(PowerShell: `$env:PHARMACORE_SOAK_MINUTES=45; node e2e/soak.mjs`).

| # | Check | Pass |
| :--- | :--- | :--- |
| 6.1 | The run completes the full window and prints `=== SOAK TRENDS ===` | ☐ |
| 6.2 | No trend line is flagged `<-- GROWTH` | ☐ |
| 6.3 | main/renderer/sidecar RSS plateaus (last5 average within ~10% of first5 after warm-up) | ☐ |
| 6.4 | JS event listeners and DOM nodes return to baseline between page visits (no per-cycle ratchet) | ☐ |

Record: paste the trend table into the #200 bench post. The same harness runs on demand in CI via
the `Desktop soak` workflow (Actions tab, 45 min default, CSV uploaded as an artifact).

## 7. Record and close

- [ ] Attach: the signed hardware sheet, the update card screenshot, the before/after version lines.
- [ ] Post the result on #200 (install, wizard, upgrade, update feed) and #201 (hardware) with the bench table from section 0 filled in.
- [ ] Open issues for anything that failed; do not ship a candidate with an unchecked section 4 or 5.

### Signing reminder

Until a certificate is bought or the SignPath secrets exist, the installer is unsigned: SmartScreen
warns on first install (1.2), while **in-app updates need no signature** (electron-updater verifies
`sha512` from `latest.yml`). Decision and costs: [desktop-release.md](desktop-release.md).
