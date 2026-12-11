# How the PharmaCore factory works / كيف يعمل المصنع

Plain words. No GitHub knowledge needed. / شرح بسيط، مش محتاج خبرة في GitHub.

## The idea in one minute / الفكرة في دقيقة

Work moves on one belt. Every change, from a person, a teammate, an AI agent or the Copilot coding agent, takes the same road:

**Issue (backlog) -> In progress -> Pull request -> All checks green -> Squash merge -> Release**

A "check" is an automatic test that GitHub runs on every pull request (PR). A PR with a red check is never merged. A robot cannot judge its own work, so the checks are the judge.

كل تغيير، من أي شخص أو ايجنت، يمشي في نفس الطريق: مهمة -> شغال عليها -> PR -> كل الفحوصات خضراء -> دمج -> إصدار. الفحوصات الأوتوماتيكية هي الحكم، ومفيش دمج مع أي فحص أحمر.

## The six steps / الخطوات

1. **Backlog.** Every task is a GitHub issue. Use the "Task" form: what, why, and acceptance criteria (how we know it is done). Label it with one `lane:` label, one `P1`/`P2`/`P3` label, and a `risk:` label if it touches money, roles, stock or the database schema.
2. **Claim.** Before you start, comment "claimed by <your name or lane>" on the issue and add `status: in-progress`. Search open PRs for the files you will touch. If someone else is there, pick another issue. This is what stops two agents from editing the same thing.
3. **Branch and build.** Branch from the latest `main`: `feat/<issue#>-<topic>`, `fix/...`, `docs/...`, `test/...`. Keep the PR small, one topic. A bug fix starts with a test that fails.
4. **Pull request.** Fill the PR template. Add `status: in-review`. Link the issue with `Closes #123`.
5. **Green checks.** Wait until every check is green on the latest commit. Fix red checks on the same PR. Never turn a check off to make it pass.
6. **Squash merge.** Merge only at all checks green, pinned to the head commit you checked. Then write one comment on issue #745 with the PR number and the merge commit. Commits carry the owner's account name `youssef50505`.

If `main` ever goes red: revert the last change first, fix it after.

## Who decides what / مين يقرر إيه

| Change | Who can merge |
| --- | --- |
| Docs, tests, UI text, refactors with no behaviour change | Any lane, at all checks green |
| Bug fixes and features | Any lane, at all checks green |
| Money maths, roles and permissions, stock rules, database schema | Needs the owner's answer first. Label `risk: owner`, ask in the issue, wait. |
| Version bump or anything that releases | Owner says yes first (see Release) |
| Repo settings, branch rules, workflows that act as the gate | Owner only, never inside a feature PR |

## Lanes / الفرق

Each lane has a `lane:` label and only files and takes work of its own kind.

- `lane: critic` finds defects by reading code and writes tests that fail first.
- `lane: audit` stress and safety checks (load, restore, security, extreme inputs).
- `lane: sales`, `lane: stock`, `lane: money-people`, `lane: clients`, `lane: platform`: the feature areas.
- `lane: factory` this pipeline: workflows, templates, docs, releases.

Many agents can run at once. The rules that keep them from colliding: one claimed issue per lane per file area, small PRs, rebase on `main` before merging, never force-push `main`.

## The checks, in plain words / الفحوصات

All run from `.github/workflows/`. Open the **Actions** tab to see them.

| Name | What it protects |
| --- | --- |
| `ci.yml` secret-scan | No password or key was committed |
| dependency-audit | No library with a known security hole |
| backend (py3.12) | Server tests pass: the suite split across shards, one job per shard, fanning in on the required name. The py3.13 shards run on `main` and nightly and report themselves; nothing waits on a py3.13 summary |
| frontend | The screens compile (type check) and build |
| frontend-tests | Screen tests pass |
| desktop, desktop-resilience | The Windows app code and its crash and restart behaviour |
| e2e | A real browser clicks through the main flows |
| postgres-suite, postgres-migration-drill, postgres-api-soak | It also works on PostgreSQL, the migration drills refuse a bad row, and the POS load test holds |
| compose-smoke | The Docker setup starts |
| `codeql.yml` | Deeper security scan, weekly and on PRs |
| `db-resilience.yml` | Database survives restarts, backup and restore |
| `nightly.yml` | Full backend tests every night |
| `soak`, `perf-load` | Long and heavy runs, started by hand |

The required checks that block a merge are listed in CONTRIBUTING.md.

## Releases / الإصدارات

Releases are automatic once the version number changes:

1. A normal PR changes the version in three files together: `backend/app/main.py`, `frontend/package.json`, `desktop/package.json`. A test fails if they differ.
2. That PR merges. When the checks on `main` are green, `auto-release.yml` starts the build for that version and `desktop-release.yml` builds the Windows installer, installs it on a clean machine, and only then tags `vX.Y.Z` and publishes the GitHub Release. A build that fails leaves no tag behind, so the same version is retried on the next green `main`.
3. Installed apps update themselves.

So **a version-bump PR is a release.** It is merged only after the owner says yes. To pause releases at any time: GitHub -> repo Settings -> Secrets and variables -> Actions -> Variables -> add `AUTO_RELEASE_PAUSED` = `true`. Delete it to resume.

The installer is not code-signed yet (SignPath application pending), so Windows may show a warning.

## Where to look / فين تلاقي إيه

- Task list: the Issues tab, and the Project board at https://github.com/users/youssef50505/projects/1
- Rules for contributors: CONTRIBUTING.md. Rules for AI agents: AGENTS.md.
- Everything else: docs/README.md
