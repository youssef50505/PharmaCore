# Auto Release: why it is off, and the gate it needs

Status on 9 December 2026. The `Auto Release` workflow (`.github/workflows/auto-release.yml`, id 436053470) is
disabled by hand in Actions (`disabled_manually`). No commit stopped it: the file has not changed since 12-01
(`279e1e14`). While it stays off, a version-bump merge publishes nothing on its own and a release is cut by hand,
as `desktop-release.md` describes.

## When it stopped

- Last run: [47776729149](https://github.com/youssef50505/PharmaCore/actions/runs/47776729149), 2026-12-07
  08:02:09Z, success, and a no-op. The log says `tag v2.0.8 already exists; nothing to release`.
- Auto Release runs on every completed `CI` run on `main`. The next green `CI` on `main` finished at 14:47:59Z the
  same day (`afcb9ce`) and started no Auto Release run at all.
- So it was disabled between 08:06Z and 14:47Z on 12-07, about eleven hours before the v2.0.9 tag.

Who disabled it, and why, is not written down anywhere reachable. A personal repository has no audit log, the
repository variables are empty (so `AUTO_RELEASE_PAUSED` was not the method used), no commit touches the workflow,
and that day's memory timeline has no entry. The evidence settles two things: it was a deliberate settings change,
and it came before the incident below, so the incident is not the reason.

## How releases still shipped while it was off (12 December 2026)

The workflow being off did not stop releases, and that is the part most likely to be misread later as "the release
path was broken for five days". It was not: `desktop-release.yml` also triggers on `push: tags: v*`, so a tag pushed
by hand builds, verifies and publishes exactly like an Auto Release dispatch. Every release in the window came that
way, and the runs say so:

| release | run | trigger |
| --- | --- | --- |
| v2.0.11 | dispatched by hand against `main` | `workflow_dispatch` |
| v2.0.12 | [48381523937](https://github.com/youssef50505/PharmaCore/actions/runs/48381523937) | `push` (tag) |
| v2.0.13 | [48620485983](https://github.com/youssef50505/PharmaCore/actions/runs/48620485983) | `push` (tag) |
| v2.0.14 | [48865320717](https://github.com/youssef50505/PharmaCore/actions/runs/48865320717) | `push` (tag) |

So the difference between off and on is not "no release" against "a release": it is **who pushes the tag**. With the
workflow off, a person does it by hand after noticing that a version bump merged. With it on, Auto Release dispatches
and `desktop-release.yml` creates the tag itself inside `publish-release`, after `verify-install`, at the commit that
was built (#2571) - so nobody has to remember, and a build that will not start leaves no tag behind.

The gate in "What a gate needs" above (items 1 and 2) is met by #2571 (`519c41798`) and guarded by
`backend/tests/test_release_workflow_order.py`, which is why the workflow was re-enabled on 12 December.

## The v2.0.9 failure, for the record

- Tag `v2.0.9` points at `12470b24` (2026-12-07 19:15:09Z). The tag push at 19:24:16Z created
  [run 47900383126](https://github.com/youssef50505/PharmaCore/actions/runs/47900383126), which ended
  `startup_failure` with **zero jobs**. No step ran, so nothing in the workflow was exercised.
- That was a GitHub incident. The status page records "Disruption with GitHub Actions" (impact critical), created
  2026-12-07 19:29:21Z, mitigated 19:56Z, resolved 20:09Z
  ([incidents API](https://www.githubstatus.com/api/v2/incidents.json)). Six other runs failed the same way in that
  window: Main validation 19:25:42Z and 19:33:06Z, CI on a pull request 19:26:13Z, Staging 19:32:57Z, CodeQL
  19:33:04Z, pages 19:29:36Z.
- Nothing was wrong with the file: `.github/workflows/desktop-release.yml` at `v2.0.9` is identical to the one on
  `main` today, and the same file succeeded 33 minutes later on `v2.0.10`.
- The only workflow change near that time is `6ca053c2` at 19:29:26Z, which adds the `installer-unsigned` job to
  `ci.yml`. It landed five minutes after the startup_failure, so it cannot be the cause, and it does not touch
  `desktop-release.yml`.

## The dispatch twenty minutes later, and the bug it found

- [Run 47902849703](https://github.com/youssef50505/PharmaCore/actions/runs/47902849703), 19:44:51Z, was dispatched
  by hand against `main`. It started, and it failed in the build job.
- The failure was ours: `desktop/tests/packaging-guard.test.ts` asserted that the frozen engine is absent ("this
  test only means something when the engine is absent, as on a PR runner: expected true to be false"). On the
  release path the engine is frozen before the tests run, so a test that passes on every pull request failed where
  the product actually ships.
- Fixed at 19:55:06Z in `92e91b8c`. Tag `v2.0.10` was pushed at 19:57:16Z, the release ran, and `v2.0.10` was
  published at 20:13:44Z.

## The scar: a version number that cannot come back

`v2.0.9` is an orphan tag. The tag exists, no GitHub Release was ever published for it (the release API answers
404), and Auto Release skips any version that already has a tag, so the number is spent and a build that failed
left a permanent mark.

The cause is the order of operations: the tag is what starts the build, so it exists before anything is built,
installed or started. `desktop-release.md` says "A failure stops the chain and nothing is published", which is true
of the Release and not of the tag.

## What a gate needs

The published release already depends on the clean-machine install. `publish-release` needs `verify-install`, which
installs silently, checks the bundled engine's health, walks the first-run wizard on the installed app, starts it,
waits for `/api/health`, then uninstalls and checks the pharmacy data folder survived. What nothing depends on is
the tag.

1. **Create the tag after the build, not before.** Auto Release already sends the version in the dispatch payload
   (`client_payload.tag`) and the build already reads it, so the tag does not have to exist for the build to run.
   Tagging in a job after `verify-install` means a build that will not start leaves nothing behind, and the next
   green `CI` on `main` retries the same version.
2. **Tag the commit that was built.** `gh release create --target <sha>`, with the sha taken from the dispatch
   payload. Without `--target` the tag lands on whatever the default branch head is at that moment, which is how a
   release ends up pointing at code nobody installed.
3. **Notice an orphan.** Today a tag with no release is skipped silently and forever. Auto Release should say so and
   either dispatch the build for that version again or fail loudly.
4. **Run the pull request's own test command on the release path**, or make those tests environment-aware. The
   packaging-guard bug is that class: green on every pull request, red where the installer is built.

Items 1 and 2 are the gate. 3 and 4 keep it honest, and they come after, because an orphan check only matters once
1 stops creating orphans.

## What has to be rewritten when the flow changes

- `docs/devops.md:20` (the Release row) describes the tag being created when CI is green.
- `docs/FACTORY.md:74` says "Releases are automatic once the version number changes", which is not true while the
  workflow is disabled.
- `docs/operations/desktop-release.md` opens with "Releases are automatic once a version bump merges" and documents
  the pause switch. The same two corrections apply there.
