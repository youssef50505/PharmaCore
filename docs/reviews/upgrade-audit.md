# Upgrade audit (2026-11-27)

Scope: backend Python packages, frontend npm packages, runtime and Docker base images.
Method: `pip list --outdated` on the pinned set, `npm outdated`, `npm audit`, `pip-audit` on a frozen Python 3.11 env. Rollback for every row is `git revert` of the merge commit.

## Done in this round

| Item | From | To | Security fix | Risk | PR |
| --- | --- | --- | --- | --- | --- |
| FastAPI + Starlette | previous pins | 0.165.0 + 1.7.0 | Yes (14 Starlette advisories to 0) | Medium, full suite passed | #350 (old fork) |
| Backend minors | see requirements.txt | cryptography 50.0.2, PyJWT 2.15.1, psycopg2-binary 2.9.13, python-multipart 0.0.34, SQLAlchemy 2.0.58, pydantic 2.14.4, uvicorn 0.54.0 | Partly (patch releases) | Low | #361 (old fork) |
| Vite + plugin-react | 6 / 4 | 8 / 6 | No | Medium, build and e2e checked | #364 (old fork) |
| lucide-react | 0.511 | 1.x | No | Low, icon names checked by build | #5 |
| recharts | 2 | 3 | No | Medium, about +28 KB bundle | #6 |
| TypeScript | 5.8 | 7 | No | Low, added `src/vite-env.d.ts` | #7 |
| reportlab | 4.4 | 5.1.2 | No | Medium, Arabic payslip PDF compared pixel for pixel, identical | #9 |
| Python runtime (CI, backend Docker) | 3.11 | 3.12 | No | Low | #8 |

## Still open

| Item | Current | Latest known | Security | Risk | Status |
| --- | --- | --- | --- | --- | --- |
| SQLAlchemy | 2.0.58 | 2.1.9 | **Done** | High, major version | Upgraded with psycopg 3 added (2.1 maps plain `postgresql://` URLs to psycopg v3); CI runs the full suite on 3.12/3.13, the Postgres smoke and the packaged desktop drill. |
| Starlette | 1.7.0 | newer 1.x exists | Unknown | Low | Pinned next to FastAPI. Bump together with FastAPI. Latest not verified here. |
| npm audit | 0 vulnerabilities | n/a | n/a | n/a | Clean |

## Docker base images (not bumped, no local Docker to build)

| Image | Tag now | Note |
| --- | --- | --- |
| backend | python:3.12-slim | Moved from 3.11 in #8. |
| frontend build | node:22-alpine | Current LTS line. Move to the next LTS when CI does. |
| frontend serve | nginx:1.30-alpine | Pinned to a minor (1.27 had 80 HIGH/CRITICAL findings in the Trivy scan, Dec 2026; moved to the 1.30 stable line). |
| proxy | caddy:2-alpine | Floating major tag, picks up patches on rebuild. |
| database | postgres:16-alpine | Floating within 16. A major upgrade needs dump and restore. Do not change without a backup plan. |

None of these were built or run locally. Bump them in a PR that has a Docker build in CI.

## Not covered by this audit

Float to Numeric money columns, the timezone setting, the role migration and anything that changes stored payroll data. Those need an owner decision, a backup, a test on a copy and a rollback plan.
