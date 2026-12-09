# Desktop release process (Windows installer)

Owner of this document: release pipeline. Workflow: `.github/workflows/desktop-release.yml`.

## Cut a release

Releases are automatic once a version bump merges. The `Auto Release` workflow does NOT bump versions itself. A normal gated PR changes the version in all version files (`desktop/package.json` + lock, `frontend/package.json` + lock, `backend/app/main.py`) and merges to `main`. When CI on that main commit finishes green and the version in `desktop/package.json` has no tag yet, the workflow dispatches the desktop release workflow below for that commit, and the tag `vX.Y.Z` is created in the last job, after the install check has passed. It skips itself when main moved meanwhile, when the newest tag already covers the commit, or when the version already has a tag, so merging fixes without a version bump publishes nothing. `backend/tests/test_version_consistency.py` checks the files agree. To pause it: set the repository variable `AUTO_RELEASE_PAUSED` to `true` (or disable the workflow in Actions). A manual tag push (`v*` or `vX.Y.Z-rcN`) still works exactly as before for a hand-cut release.

The manual flow, for the record:

1. The product has one version number (`desktop/package.json`, `frontend/package.json`, `backend/app/main.py` move together, CONTRIBUTING.md rule 9). Change it in a PR when a new version is due.
2. Merge the PR, then tag the merge commit. The tag is `v` plus that version, or `v` plus that version and `-rcN` for a release candidate:
   ```bash
   git tag v2.0.0-rc1
   git push origin v2.0.0-rc1
   ```
3. The workflow runs three jobs in order. A failure stops the chain and nothing is published:
   - **build-windows-installer**: freezes the engine (PyInstaller), builds the frontend, runs the desktop tests, builds the NSIS installer, and checks that `PharmaCore-ERP-Setup-<version>.exe`, its `.blockmap` and `latest.yml` exist.
   - **verify-install**: on a fresh Windows runner it installs silently, runs the bundled engine health check, starts the installed app and waits for `/api/health` on port 18420, then uninstalls silently and checks the pharmacy data folder (`%APPDATA%\PharmaCore ERP`) is still there.
   - **publish-release** (tag pushes and auto-release dispatches only): for an auto-release dispatch it creates the tag `vX.Y.Z` at the commit that was built and installed (a tag push already has one, and a tag pointing anywhere else fails the job), then creates the GitHub Release with the installer and blockmap, then uploads `latest.yml` last. A tag with a suffix (`-rc1`) is marked pre-release.

Running the workflow by hand (Actions, Run workflow) does the build and the install check but never publishes.

## The pre-tag gate

A green CI run on a pull request is a statement about that pull request, and a green CI run on `main` is not a verdict on `main` either: `ci.yml` cancels its push runs through the tip guard, so a head can lose its verdict to a newer push. `Main validation` is the run that answers "is this head green", and it has no tip guard.

So a release is tagged only from a commit whose `Main validation` run concluded success. `scripts/release_gate.sh` checks that and refuses to tag otherwise:

```bash
TOKEN_FILE=/path/to/token scripts/release_gate.sh          # check only; exit 0 only when every gate passes
TOKEN_FILE=/path/to/token scripts/release_gate.sh --tag    # check, then create and push the annotated tag
```

It refuses when the five version files disagree or are not `X.Y.Z`; when `Main validation` on that exact sha is missing, cancelled (a newer push took its place) or not success; when `CI` on that sha is not success; or when the version already has a tag. A cancelled or missing verdict means that head has no verdict: wait for the newest head to conclude and tag that one, never the head you happen to have.

## Version numbers

Main keeps one product version (2.0.0). Tagging `v2.0.0-rc1` builds the installer as `2.0.0-rc1`: the workflow stamps the tag's version into `desktop/package.json` at build time only (nothing is committed). So the installer is `PharmaCore-ERP-Setup-2.0.0-rc1.exe`, and `latest.yml` says `2.0.0-rc1`. The app orders versions as `2.0.0-rc1` < `2.0.0-rc2` < `2.0.0`, so a pharmacy on a candidate is offered the final release.

## How installed apps find updates

The app reads `latest.yml` from the update feed URL: the setting `updateFeedUrl` in the desktop config, else the `PHARMACORE_UPDATE_FEED_URL` environment variable, else the default
`https://github.com/youssef50505/PharmaCore/releases/latest/download`.
It shows "update available" with the installer link; the user downloads and runs the installer, and data is kept (the installer never deletes `%APPDATA%\PharmaCore ERP`).

Limits to know:

- **Releases are published.** GitHub Releases carry `latest.yml`, the installer and its blockmap (v2.0.1 and v2.0.2 at the time of writing), so `releases/latest/download/latest.yml` is served.
- **`releases/latest` skips pre-releases.** While only `-rc` releases exist, the default feed has nothing to offer. This resolves itself at the first final release.
- If the repository is ever made private again, the default feed stops working: GitHub does not serve release files of a private repository to anonymous users. Either keep it public or publish the release assets to a public repository and change the feed URL in `desktop/electron-builder.config.cjs` and `desktop/src/updater/autoUpdater.ts` (a test fails if the two differ).
- The in-app installer needs an installed app: a development run (`npm start`) refuses to check, because there is no installed package to replace.

## Updating from inside the app

The installed app checks the feed itself (`desktop/src/updater/installer.ts`, electron-updater) and can download the update in place. Settings -> Desktop shows the current version, the new version, the release notes, a download with a progress bar, and a "Restart and update" button.

What the app deliberately does not do:

- **No silent install.** `autoDownload` and `autoInstallOnAppQuit` are off, so a till never restarts in the middle of a sale. The user starts the download, and the restart happens only when they press the button.
- **No unsigned-install shortcut.** electron-updater verifies the download against the `sha512` in `latest.yml`. The build is unsigned, so Windows SmartScreen still warns on the *first* install of the app; an in-app update of an already installed app does not need a signature.

Before quitting for the installer the app takes one more local backup; if that backup fails the update still goes ahead and the failure is written to the desktop log. The engine's `safe_upgrade` takes its own backup before running migrations on the next start.

## Code signing decision (owner)

The installer is **not signed**. Windows SmartScreen shows "Windows protected your PC / Unknown publisher" on first run; the user clicks "More info" then "Run anyway". Options:

| Option | Cost (check current prices) | Effect |
| --- | --- | --- |
| Stay unsigned | 0 | SmartScreen warning on every new version. Fine for pilot pharmacies you hand the installer to. |
| OV code-signing certificate | roughly 100-400 USD per year | Publisher name shown. SmartScreen warning fades only after reputation builds. |
| EV certificate or Azure Trusted Signing | roughly 250-600 USD per year (EV), about 10 USD per month (Azure) | Best SmartScreen behaviour. Needs a registered business or verified identity. |

Recommendation: ship the release candidate unsigned to pilot pharmacies, buy a certificate before public launch.

## Free code signing via SignPath Foundation

The pipeline is already wired for free OSS signing by [SignPath Foundation](https://signpath.org/) (certificate shown as publisher "SignPath Foundation"; requires an OSI-approved license in the repo). It turns on by itself once these repository secrets exist (Settings > Secrets and variables > Actions):

| Secret | Where it comes from |
| --- | --- |
| `SIGNPATH_API_TOKEN` | SignPath.io project, API token |
| `SIGNPATH_ORGANIZATION_ID` | SignPath.io organization settings |
| `SIGNPATH_PROJECT_SLUG` | the SignPath project slug |
| `SIGNPATH_SIGNING_POLICY_SLUG` | optional, defaults to `release-signing` |

Until all three required secrets exist the build ships unsigned exactly as before (the signing steps skip themselves). When they exist: the unsigned installer is uploaded, signed by SignPath, the signed exe replaces it, its Authenticode signature is verified, and the blockmap plus `latest.yml` are regenerated for the signed bytes (`desktop/scripts/refresh-latest-yml.mjs`) so the auto-update feed keeps matching the installer. If a paid certificate is bought later instead, store it as a repository secret (never in the code) and adapt the same step.
