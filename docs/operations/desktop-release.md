# Desktop release process (Windows installer)

Owner of this document: release pipeline. Workflow: `.github/workflows/desktop-release.yml`.

## Cut a release

1. The product has one version number (`desktop/package.json`, `frontend/package.json`, `backend/app/main.py` move together, CONTRIBUTING.md rule 9). Change it in a PR when a new version is due.
2. Merge the PR, then tag the merge commit. The tag is `v` plus that version, or `v` plus that version and `-rcN` for a release candidate:
   ```bash
   git tag v2.0.0-rc1
   git push origin v2.0.0-rc1
   ```
3. The workflow runs three jobs in order. A failure stops the chain and nothing is published:
   - **build-windows-installer**: freezes the engine (PyInstaller), builds the frontend, runs the desktop tests, builds the NSIS installer, and checks that `PharmaCore-ERP-Setup-<version>.exe`, its `.blockmap` and `latest.yml` exist.
   - **verify-install**: on a fresh Windows runner it installs silently, runs the bundled engine health check, starts the installed app and waits for `/api/health` on port 18420, then uninstalls silently and checks the pharmacy data folder (`%APPDATA%\PharmaCore ERP`) is still there.
   - **publish-release** (tags only): creates the GitHub Release with the installer and blockmap, then uploads `latest.yml` last. A tag with a suffix (`-rc1`) is marked pre-release.

Running the workflow by hand (Actions, Run workflow) does the build and the install check but never publishes.

## Version numbers

Main keeps one product version (2.0.0). Tagging `v2.0.0-rc1` builds the installer as `2.0.0-rc1`: the workflow stamps the tag's version into `desktop/package.json` at build time only (nothing is committed). So the installer is `PharmaCore-ERP-Setup-2.0.0-rc1.exe`, and `latest.yml` says `2.0.0-rc1`. The app orders versions as `2.0.0-rc1` < `2.0.0-rc2` < `2.0.0`, so a pharmacy on a candidate is offered the final release.

## How installed apps find updates

The app reads `latest.yml` from the update feed URL: the setting `updateFeedUrl` in the desktop config, else the `PHARMACORE_UPDATE_FEED_URL` environment variable, else the default
`https://github.com/youssef50505/PharmaCore/releases/latest/download`.
It shows "update available" with the installer link; the user downloads and runs the installer, and data is kept (the installer never deletes `%APPDATA%\PharmaCore ERP`).

Limits to know:

- **The repository is private.** GitHub does not serve release files of a private repository to anonymous users, so the default feed answers 404 until the feed is public. Owner decision: make the repository public, or publish release files to a separate public repository (then change the feed URL in `desktop/electron-builder.config.cjs` and `desktop/src/updater/autoUpdater.ts`; a test fails if the two differ).
- **`releases/latest` skips pre-releases.** While only `-rc` releases exist, the default feed has nothing to offer. This resolves itself at the first final release.
- Updates are notify and download, not silent in-place install. Silent install (electron-updater) is the next step and works best once the installer is code signed.

## Code signing decision (owner)

The installer is **not signed**. Windows SmartScreen shows "Windows protected your PC / Unknown publisher" on first run; the user clicks "More info" then "Run anyway". Options:

| Option | Cost (check current prices) | Effect |
| --- | --- | --- |
| Stay unsigned | 0 | SmartScreen warning on every new version. Fine for pilot pharmacies you hand the installer to. |
| OV code-signing certificate | roughly 100-400 USD per year | Publisher name shown. SmartScreen warning fades only after reputation builds. |
| EV certificate or Azure Trusted Signing | roughly 250-600 USD per year (EV), about 10 USD per month (Azure) | Best SmartScreen behaviour. Needs a registered business or verified identity. |

Recommendation: ship the release candidate unsigned to pilot pharmacies, buy a certificate before public launch. If a certificate is bought, store it as a repository secret (never in the code) and add the signing variables to the "Build, Test & Package" step. The pipeline needs no other change.
