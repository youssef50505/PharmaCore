# Threat model — PharmaCore backend and desktop app

Scope: the FastAPI backend (embedded desktop sidecar and LAN server), the Electron desktop shell,
and the data they hold. First written 2026-11-28 alongside the audit-log hash chain (migration 0020).
Update it when a trust boundary or a control changes.

## What we protect

- Sales, stock, purchase and payroll data (money and privacy).
- The audit trail (who did what) — it is the evidence when cash or stock goes missing.
- Credentials: password hashes, PINs, the JWT secret, ETA e-invoice credentials.
- The till: shift cash, drawer expenses, blind-count honesty.

## Who attacks

1. **Curious staff** — a cashier or assistant with a login who tries to see or do more than their role.
2. **A thief with physical access** — someone at the pharmacy computer, or who steals the PC/backup USB.
3. **Anyone on the shop LAN** — in multi-device mode the backend listens on the network (0.0.0.0), so a
   customer on the pharmacy Wi-Fi can reach the API.
4. **Supply chain** — a compromised Python/npm dependency.

## Trust boundaries

- Browser/Electron renderer ↔ HTTP API (every request authenticated by JWT).
- API ↔ database file / PostgreSQL server.
- The installer and updates ↔ the pharmacy PC (covered by the code-signing owner decisions).
- Backup/restore and export/import files ↔ the database.

## Controls by area, and what is still open

### Auth and sessions
- Passwords bcrypt-hashed; PINs hashed the same way; JWT (HS256) with required `exp`/`sub`, 12 h expiry,
  logout revocation list, per-user token version bump on reset/deactivate.
- Login throttling is DB-backed, per username+IP (strict) and per username (loose, so a distributed
  guesser is slowed but the owner is never locked out long). See docs/security/login-throttle.md.
- Shared-device quick switch: tap-switch is only for staff with no PIN and no sensitive capability;
  owner/shift-manager always need a credential; PIN set requires the account password; wrong-PIN
  attempts are throttled.
- Open risk: tokens are bearer tokens on a LAN; the API is plain HTTP on the shop network. A network
  attacker who sniffs a token replays it for up to 12 h. Mitigation today: none (acceptable for a
  private shop LAN; revisit if Wi-Fi is shared with customers).

### Roles and permissions
- 4 roles (owner, pharmacist, assistant/cashier, delivery) plus per-user allow/deny overrides;
  matrix in docs/security/roles-and-permissions.md. Branch scoping is enforced at the router guard
  and re-checked on objects found by id (`in_own_branch`).
- Every authenticated request is re-attributed to the work session (`sid` claim); a screen showing
  user A sending user B's token is refused with 409 and audited.

### Input validation and SQL injection
- Pydantic schemas bound every request body; money fields are Numeric with gt/le limits.
- All queries go through SQLAlchemy ORM or bound parameters; the only f-string SQL is in
  migration helpers where table/column names are code constants, never request data.
- Search text is escaped for LIKE patterns (`escape_like`).

### File upload and import paths
- Catalog/medicine imports accept CSV/XLSX with a capped field size and row-level validation;
  files are read in memory, never written to a server path derived from the upload name.
- Backup/restore and data export work on server-side paths only; export downloads are generated
  server-side and deleted after sending. Restore requires the owner and makes a safety copy first.

### Secrets handling
- No secrets in source. JWT secret comes from PHARMACORE_SECRET_KEY or a 0600 file created next to
  the database. Backup files and snapshot files are written 0600.
- **Owner decision pending (OWNER-DECISIONS #7):** on the LAN server, set PHARMACORE_SECRET_KEY in the
  environment instead of relying on the auto-generated file, so a stolen database/backup alone cannot
  forge tokens or re-seal the audit chain.

### LAN mode exposure
- Desktop binds 127.0.0.1 by default; multi-device server mode binds 0.0.0.0 deliberately.
- CORS allows only configured origins (localhost dev ports by default); credentials included, methods
  and headers open — a LAN attacker cannot drive the API from an arbitrary web page because the
  pharmacy UI origin is not in the allow list, but CORS is not authentication: every endpoint still
  requires a valid token.
- Baseline security headers on every response (nosniff, DENY framing, same-origin referrer).
- `/api/health` is public and reveals only liveness. Everything else needs a token.

### Audit log integrity
- Every audit row is sealed with an HMAC-SHA256 chained to the previous row (`entry_hash`, migration
  0020), keyed with the server secret. Editing, deleting or reordering a sealed row breaks the chain.
- Owner-only check: `GET /api/security/audit-logs/verify` replays the chain and reports
  `{ok, checked_rows, legacy_rows, first_bad_id, reason}`. Rows from before 0020 are "legacy"
  (unsealed) and skipped.
- Residual: an attacker who has BOTH the database and the secret key file can re-seal the chain —
  hence the owner decision above. Verification is per-installation: a database imported from another
  machine (different secret) will not verify; that is expected, not an attack sign.

### Dependencies
- All backend pins in backend/requirements.txt; there is no update bot: dependency and base-image bumps are
  raised by hand (Dependabot was removed on 5 Dec 2026, docs/devops.md).
- No known-vulnerable versions at time of writing. `dependency-audit` in ci.yml runs `pip-audit` on the
  backend pins and `npm audit --audit-level=high` on the desktop and frontend and fails on a high finding,
  so a vulnerable pin blocks the pull request that adds it.

## Out of scope (accepted)

- Full disk encryption of the pharmacy PC (Windows edition dependent; noted in the install guide).
- TLS on the shop LAN (no CA for a private network; bearer-token sniffing risk accepted above).
- Defense against the pharmacy owner themselves: the owner is the trust root by design.
