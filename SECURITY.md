# PharmaCore — Security Policy & Production Hardening

**Last updated:** November 2026 (aligned with `docs/security-production.md`)

---

## 1) Reporting a vulnerability

For production security issues, **do not open a public issue**.
Instead, contact the project maintainers privately and include:

- A description of the vulnerability.
- Steps to reproduce.
- Affected versions (tag / branch).
- Impact assessment (CVSS-style, 0–10).

We will acknowledge receipt within 48 hours and provide a remediation timeline.

---

## 2) Default security posture

| Layer | Control | Status |
|---|---|---|
| **Authentication** | PBKDF2-SHA256, **600,000 iterations** | ✅ Hardened |
| **Session** | HS256 JWT, **12h TTL**, `jti` revocation denylist | ✅ Active |
| **Brute force** | DB-backed login throttling (exponential) | ✅ Active |
| **Password hashing** | Per-user per-session salt + PBKDF2 600k | ✅ Hardened |
| **Token revocation** | `revoked_tokens` denylist for forced logout across sessions | ✅ Active |
| **Money math** | `Numeric(14,2)` / `Numeric(14,4)` + `Decimal` helpers, `ROUND_HALF_UP` | ✅ Fixed (v1.0) |
| **SQL injection** | SQLAlchemy ORM + parameterized queries only; no raw SQL in routers | ✅ Controlled |
| **Branch isolation** | `branch_scope` middleware enforced on every data access | ✅ Active |
| **Race conditions** | SQLAlchemy `with_for_update()` + advisory locks on PostgreSQL | ✅ Active |
| **API auth** | CSRF token + per-session attestation on sensitive ops | ✅ Active |
| **Session attribution** | `X-Active-User-Id` + `session_id` auto-stamping on all writes | ✅ Active |
| **Audit log** | Immutable `audit_logs` with `session_id`, `branch_id`, `request_id` | ✅ Active |
| **Diagnostics** | `GET /api/admin/diagnostics` (redacted) | ✅ Active |
| **Backups** | Encrypted (AES-256-GCM key) + atomic + pre-restore safety backup | ✅ Active |

---

## 3) Production checklist (before going live)

1. **Secrets** — `PHARMACORE_SECRET_KEY` must be a long random string. Do **not** commit it.
2. **Database** — Use **PostgreSQL 16** for production. SQLite is for local development and single-PC desktop.
3. **Admin password** — Set `PHARMACORE_ADMIN_PASSWORD` to a strong value. Empty admin password is only for headless demo mode.
4. **Demo data** — Set `PHARMACORE_DEMO_DATA=0` for production. Run the seed with demo data only in development.
5. **Logs** — `PHARMACORE_LOG_LEVEL=INFO` (minimum). Never `DEBUG` in production.
6. **Backups** — Schedule `PHARMACORE_BACKUP_KEY` + encrypted backups outside the app install folder.
7. **Backups verification** — Run `python -m backend.scripts.verify_sidecar --health-check` periodically.
8. **Error handling** — The diagnostic endpoint (`/api/admin/diagnostics`) returns only non-secrets. No secrets, no DB dumps, no full stack traces.
9. **Trusted hosts** — `PHARMACORE_CORS_ORIGINS` must be set to your exact domains.
10. **Updates** — Keep the desktop sidecar and backend updated. Use the commercial installer or `desktop-release.yml` workflow `v*` tags.

---

## 4) Restrictions & forbidden actions

- Never commit `.env`, `backend/data/*.db`, `backups/*`, or secrets.
- Never attach DB dumps or full stack traces to production errors.
- Never change money columns without owner approval (schema change sensitive).
- Never modify the audit log or the `revoked_tokens` table directly; they are read-only from the app.
- Never use `Float` for monetary values in new code.
- Never disable `branch_scope` middleware; it is the data-integrity boundary for multi-branch deployments.

---

## 5) Security test gates (CI)

The CI runs the following security-related gates:

| Gate | What it checks |
|---|---|
| `test_security.py` | Auth/Authorization, RBAC, session checks |
| `test_auth_flow_hardening.py` | Login flow, throttling, password policy |
| `test_jwt_hardening.py` | JWT signature, revocation, token_version |
| `test_login_throttle_*.py` | Rate limiting, exponential backoff |
| `test_branch_scope.py` / `test_branch_scoping.py` | Data isolation across branches |
| `test_db_guards.py` | Foreign keys, checks, unique constraints |
| `test_data_integrity.py` | Consistency checks on writes |
| `test_audit*.py` | Audit log immutability, export, filtering |
| `test_idempotency_keys.py` | Idempotent replay protection |
| `test_go_live.py` | Production readiness checks |

Run them locally before opening a PR:

```bash
cd backend && python -m pytest tests/test_security.py tests/test_auth_flow_hardening.py -q
```

See [docs/TESTING.md](docs/TESTING.md) for the full verification matrix.

---

## 6) Secrets management

- **Development:** `PHARMACORE_SECRET_KEY` or auto-generated at first start (`backend/data/.secret_key`).
- **Production (self-hosted):** Set the variable in your process manager (systemd, Docker, IAM) or in a secrets store (Vault, AWS Secrets Manager).
- **Production (cloud):** Use your cloud provider's secret management. The app reads from the environment, not from files.

Never commit secrets. The repository `.gitignore` blocks `*.db`, `*.db-wal`, `*.db-shm`, and `backend/data/*.db`.

---

## 7) Cryptographic baselines

- **Password hashing:** PBKDF2-HMAC-SHA256, **600,000 iterations** (OWASP 2023 recommendation).
- **JWT:** HS256, 12h TTL, `jti` in the payload for revocation lookups.
- **Money:** `Numeric(14,2)` / `Numeric(14,4)` with `asdecimal=False`.
- **Backups:** AES-256-GCM with `PHARMACORE_BACKUP_KEY` (passphrase).
- **Transport:** TLS required on production (use Caddy in Docker, or your hosting HTTPS).

---

## 8) Regulatory alignment (Egypt / MENA)

PharmaCore is designed for Egypt and MENA markets. When deploying for a pharmacy:

- Use the correct **timezone** (`PHARMACORE_TZ=Africa/Cairo` default).
- Activate **E-Invoice (ZATCA TLV)** for e-receipt support (FR-20/ETA).
- Align **audit logging** with your internal audit requirements.
- Ensure **POS cash drawer** operations are documented and approved by the owner.

---

*This policy is a living document. Review and update quarterly, or when a vulnerability is discovered.*
