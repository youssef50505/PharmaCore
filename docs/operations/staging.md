# Staging

What staging is here: **a full run of the production-style stack on a throwaway runner**, plus a documented one-line
path to a real staging host when the owner wants one. There is no shared staging server today, and this page does not
pretend otherwise.

## What runs

`.github/workflows/staging.yml`, on every push to `main` and on demand (Actions → Staging → Run workflow):

1. writes a `.env` for `docker-compose.yml` (generated per run, thrown away),
2. `docker compose up -d --build` — the same compose file a real server uses, so the images, migrations and startup
   order are the production ones,
3. waits for `/api/health`,
4. runs `deploy/smoke.sh`: health with a real database check, admin login, an authenticated call, and a wrong password
   rejected (proves auth is actually on),
5. keeps `staging-stack.txt` (compose state + last 400 log lines) as an artifact, pass or fail,
6. tears the stack down.

The run is attached to the **`staging` GitHub Environment**, so it appears under the repository's Deployments, and
anything added to that environment later (required reviewers, an environment secret, a URL) applies to it without
editing the workflow.

Free: public repository, GitHub-hosted runner minutes and the artifact retention are included.

## The one-line path to a real staging host

When a host exists, nothing in the workflow has to be rewritten:

1. Point a small VM (or a spare PC) at this repository: install Docker, `git clone`, then on the host

   ```bash
   cp .env.example .env      # fill POSTGRES_PASSWORD, PHARMACORE_SECRET_KEY, PHARMACORE_ADMIN_PASSWORD
   docker compose up -d --build
   ./deploy/smoke.sh http://localhost:8080 "$PHARMACORE_ADMIN_PASSWORD"
   ```

   `docs/deployment-docker.md` has the HTTPS/Caddy variant.
2. In GitHub: Settings → Secrets and variables → Actions → **Variables**: add `STAGING_URL`
   (e.g. `https://staging.example.com`). **Secrets**: add `STAGING_ADMIN_PASSWORD`.

The staging workflow then runs the same smoke against that host in its last step, so the deployment check and the
stack check are one run. Delete the variable to go back to the local build-only run.

## Environments

| Environment | Used by | Purpose |
| --- | --- | --- |
| `staging` | `staging.yml` | Every staging run; add required reviewers here if the owner wants to approve staging deploys. |
| `production` | nothing yet | Reserved for the day a deploy step exists; add protection rules (reviewers, wait timer, branch restriction) here first. |

Both are ordinary GitHub Environments, free on a public repository. A workflow that names an environment gets its
secrets and protection rules; that is the whole mechanism.

## What this does not do

- It does not deploy anything to the owner's machines, and it does not touch a pharmacy's data.
- It does not replace `compose-smoke` in `ci.yml`, which gates merges. Staging is a deployment rehearsal, not a gate.
- A green staging run is not a promise about a specific pharmacy's PC: the desktop app is the main product and its
  checks are in `ci.yml` (`desktop`, `desktop-resilience`) and `desktop-release.yml`.
