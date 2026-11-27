# Public API Design Proposal — Scoped API Keys (`/api/v1`)

**Status: proposal. No code written. This needs the owner's approval before implementation (decision D-02 in the
[roadmap](roadmap.md)).**

Audience: the owner and the engineering lanes. Everything here is a design decision to be argued with, not a
description of what exists.

---

## 1. Why

Three real requests, in the order they arrived:

1. **Accounting.** An accountant wants sales, purchases and payments as data, not PDFs, so he can post them in his own
   program. Today he gets Excel exports.
2. **Storefront and delivery.** A pharmacy that sells over WhatsApp or a small online store needs stock and prices read
   from PharmaCore and orders written back as sales.
3. **Distributor and BI.** A chain owner wants his own dashboard across branches, and a distributor wants to see what
   the pharmacy is short of.

Two competitors already advertise this: KanariRx sells a "Partner API v1 with scoped tokens per integration", and
PharmaEdge bundles "team, security & API" into its published plan ([competitor analysis](competitor-analysis.md) §3.3,
§3.4). Without an API, the answer to every integration request is a CSV.

The point of this document is to decide **how**, before a single endpoint exists, because API auth is the kind of
decision that is expensive to reverse: a leaked key or a too-wide scope is a data breach, and a badly scoped key
model is a migration later.

---

## 2. What this is not

- Not a replacement for the app's JWT auth. Humans keep logging in with passwords and PINs; keys are for machines.
- Not a public developer platform with self-serve signup. Keys are created by the owner inside the pharmacy's own
  install.
- Not a way to reach everything. No scopes for user management, settings writes, backup/restore, payroll data or
  password endpoints in v1 — and some of those never.
- Not a hosted multi-tenant service. One install = one pharmacy (with its branches), as today.

---

## 3. Principles

| # | Principle | Consequence |
| --- | --- | --- |
| P1 | **Read-first.** v1 ships read scopes only. | Writes (a sale from a storefront) come in v1.1 after the read surface is proven. |
| P2 | **Least privilege by default.** A new key has zero scopes until one is ticked. | No "admin key" shortcut. |
| P3 | **Effective permission is an intersection.** | Key scopes ∩ the owning principal's permissions ∩ branch scope, evaluated per request. A scope can never grant more than the install allows. |
| P4 | **Every call is attributable.** | Each request resolves to a service principal and a key id, and writes are audited with both. |
| P5 | **Secrets are shown once and stored hashed.** | The database never holds a usable key. |
| P6 | **Versioned surface.** | `/api/v1` is frozen per major version; additive changes only inside a version. |
| P7 | **The existing app is untouched.** | No change to JWT routes, middleware order or the current `/api` paths. |

---

## 4. Key model

### 4.1 Token format

```
pck_live_<key_id>_<secret>
        │        └── 32 random bytes, base64url, 43 chars
        └── 10-char public identifier, indexed, safe to log and display
```

- `pck_` prefix so a leaked key is recognisable in a log or a screenshot and can be revoked on sight.
- The key id travels in the token so verification is one indexed lookup, not a scan over every hash.
- The secret is generated server-side with `secrets.token_urlsafe(32)`. Nobody types it.

### 4.2 Storage and verification

| Field | Type | Notes |
| --- | --- | --- |
| `id` | int PK | |
| `key_id` | str(16) unique | Public identifier, first part of the token |
| `name` | str(80) | "Shopify storefront", "Accountant export" |
| `secret_hash` | str(64) | `sha256(secret)` hex |
| `prefix` | str(12) | Display only, e.g. `pck_live_a1b2` |
| `scopes` | JSON list / join table | See §5 |
| `branch_id` | int null | Null = all branches, owner-only to create |
| `created_by` | int FK users | Owner only in v1 |
| `created_at`, `last_used_at`, `expires_at`, `revoked_at`, `revoked_by` | timestamps | |
| `rate_limit_per_min` | int default 120 | Per key |
| `ip_allowlist` | JSON list null | Optional CIDR list |

**Why SHA-256 and not the PBKDF2 used for passwords:** a 32-byte random secret has ~256 bits of entropy, so there is
nothing to slow down; a single SHA-256 is enough and keeps per-request auth in microseconds. Passwords need PBKDF2
600k because humans pick weak ones. Storing the hash (not the secret) means a database copy cannot be replayed.

Verification is a constant-time compare (`hmac.compare_digest`) of the presented secret's hash against `secret_hash`,
after looking the row up by `key_id`, plus the checks: not revoked, not expired, and — if set — the client IP is in
the allowlist.

### 4.3 The principal a key acts as

Two options, and this is the most important decision in the document.

| Option | How it works | Risk |
| --- | --- | --- |
| **A. Bind the key to its creator** | The key acts as the owner's user row | Every key inherits owner powers; one over-broad scope check and an integration can read payroll |
| **B. Dedicated service principal (recommended)** | Each key is linked to a non-login user row (`is_service = true`, no password, no PIN, cannot be used at `/api/auth/login` or `/api/auth/switch`), with a baseline role of `assistant` and **only** the scopes granted | More plumbing (a user row per key, or one service user per install) |

Recommendation: **B**, with one service principal per install (`api@<install>`) shared by its keys, distinguished in
the audit log by key id. It keeps the permission code path identical to today (`effective_roles`, `branch_scope`,
capabilities) while making sure a key can never be more powerful than its scopes. A key must also never be able to
call user-management, settings-write, backup or password endpoints, whatever its scopes say — enforced by an explicit
deny list in the dependency, not by hope.

---

## 5. Scope taxonomy (v1)

Format `resource:action`. Ticked per key by the owner at creation and editable later.

| Scope | Grants | Maps to today's surface |
| --- | --- | --- |
| `catalog:read` | medicines, batches, barcodes, price tiers | `GET /api/medicines`, `/api/medicines/barcode/{code}` |
| `inventory:read` | stock per branch, expirations, movements | `/api/inventory/overview`, `/api/expirations` |
| `sales:read` | sales list, one sale, receipt PDF | `/api/sales`, `/api/sales/{id}/receipt/pdf` |
| `customers:read` | customers and credit balances (**no** confidential notes) | `/api/customers` |
| `shifts:read` | current and past shifts, closing summary | `/api/shifts`, `/api/shifts/current` |
| `shortages:read` | shortage book and refill-due list | `/api/shortages`, `/api/shortages/refills-due` |
| `purchasing:read` | purchase orders, supplier statements | `/api/purchases`, `/api/suppliers/{id}/statement` |
| `reports:read` | daily closing, sales by period, stock value (cost only if the install allows) | `/api/reports/*` |
| `finance:read` | P&L, expenses — **owner approval, off by default** | `/api/finance/summary` |
| `webhooks:manage` | create, list, delete webhook endpoints | new |

Deliberately excluded from v1: `sales:write`, `customers:write`, `inventory:write`, `hr:*`, `users:*`, `settings:write`,
`backup:*`, `auth:*`. Each one is a separate argument later.

**Scope rules**
- A scope can only *narrow* what the service principal's role allows. `finance:read` on a key whose principal is
  `assistant` returns 403, not money.
- `customers:read` never returns confidential customer notes (today those are role-gated; they stay gated).
- Cost and profit fields follow the existing capability checks (`see_profit`, `finance`), not the scope alone.
- Branch scoping applies exactly as it does for JWT users: a key bound to branch 2 cannot read branch 3.

---

## 6. Endpoint surface (v1)

All under `/api/v1`, JSON, same error envelope as today (`detail` string, plus `code` for machine handling).

| Method & path | Scope | Notes |
| --- | --- | --- |
| `GET /api/v1/health` | none (still requires a key) | version, database state, build sha |
| `GET /api/v1/medicines` | `catalog:read` | `limit`/`offset`, `X-Total-Count`, `q`, `barcode` |
| `GET /api/v1/medicines/{id}` | `catalog:read` | includes batches with expiry |
| `GET /api/v1/inventory/stock` | `inventory:read` | per medicine per branch, `below_reorder=true` filter |
| `GET /api/v1/inventory/expirations` | `inventory:read` | `days=30` window |
| `GET /api/v1/sales` | `sales:read` | `from`, `to`, `branch_id`, paginated |
| `GET /api/v1/sales/{id}` | `sales:read` | line items, payments, `eta_status` |
| `GET /api/v1/sales/{id}/receipt.pdf` | `sales:read` | binary, same renderer as the app |
| `GET /api/v1/customers` | `customers:read` | no confidential notes |
| `GET /api/v1/shifts` | `shifts:read` | open/closed, variance |
| `GET /api/v1/shortages` | `shortages:read` | status filter |
| `GET /api/v1/reports/daily-closing` | `reports:read` | date required |
| `POST /api/v1/webhooks` | `webhooks:manage` | url, events, secret returned once |
| `GET /api/v1/webhooks` / `DELETE /api/v1/webhooks/{id}` | `webhooks:manage` | |

**Contract conventions** (same as the app, so integrators learn one set):
- Pagination: `limit` (default 100, max 500) + `offset`, total in `X-Total-Count`.
- ETag/`If-Match` on any future update endpoint.
- `Idempotency-Key` on future POSTs.
- Errors: `400` validation, `401` missing/unknown key, `403` scope or branch, `404`, `409` conflict, `429` rate limit
  with `Retry-After`.
- Timestamps ISO-8601 with the pharmacy's offset (`Africa/Cairo`), money as strings with two decimals (never floats),
  so a JavaScript client cannot round a piaster away.

**Middleware gap to handle:** `IdempotencyMiddleware` reads the subject from JWT claims
(`backend/app/core/idempotency.py`, `_claims(headers).get("sub")`). API-key requests carry no JWT, so v1 read
endpoints are unaffected, but the first write endpoint (v1.1) must extend the middleware to resolve the service
principal — a named task, not a surprise.

---

## 7. Rate limiting and abuse

- Token bucket per key, default **120 requests/minute**, burst 20. `429` with `Retry-After`.
- Counters must survive `WEB_CONCURRENCY > 1`. Without Redis, use a small `api_key_rate` table with a fixed
  one-minute window and a `SELECT ... FOR UPDATE` (the same pattern as the existing write locks); a wrong-but-cheap
  limiter is better than an in-memory limiter that triples the limit when workers scale.
- A key that hits `429` more than 50 times in an hour gets an owner notification, not an automatic ban.
- Optional per-key IP allowlist for the accountant-style integrations.

---

## 8. Webhooks

| Event | Fires when |
| --- | --- |
| `sale.created` | a sale commits |
| `shift.closed` | a shift closes, with variance |
| `stock.low` | stock crosses the reorder level |
| `shortage.created` | a shortage is logged |

- Delivery: `POST` JSON to the endpoint URL, header `X-PharmaCore-Signature: t=<unix>,v1=<hex hmac-sha256 of
  "<t>.<body>" with the endpoint secret>`. Receivers reject a timestamp older than 5 minutes.
- Retries: 5 attempts, exponential (1m, 5m, 30m, 2h, 6h), then marked failed and visible in the app.
- Delivery log kept 30 days: status, attempt count, response code, duration. No response body stored (it may contain
  customer data).
- An endpoint failing 20 consecutive deliveries is disabled and the owner is notified.

---

## 9. Security checklist for the implementation PR

- [ ] Secret shown exactly once, at creation; never retrievable afterwards; only `prefix` and `key_id` displayed.
- [ ] Revocation is immediate: every request checks the row (no long-lived cache), and a revoked key returns `401`
      with a distinct code so integrations can alert instead of retrying forever.
- [ ] Rotation: create a second key, move the integration, revoke the first. Two active keys per name allowed.
- [ ] Key id and key name in every audit row; full token never logged, never in URLs, redacted in diagnostics bundles.
- [ ] Deny list blocks `users:*`, `settings:write`, `backup:*`, `auth:*` regardless of scope.
- [ ] TLS required in production; the API refuses plain HTTP when `PHARMACORE_STRICT_CONFIG=1`.
- [ ] `401` for unknown key id and wrong secret alike (no oracle about which key ids exist).
- [ ] Tests: expired key, revoked key, wrong branch, scope escalation attempt, rate limit, hash-only storage, secret
      not in any response body, audit row written for a write endpoint.

---

## 10. Data model and migration

One Alembic migration (one migration per PR, renumber after pulling `main`):

```
api_keys(id, key_id UNIQUE, name, secret_hash, prefix, scopes JSON, branch_id FK NULL,
         created_by FK users, created_at, last_used_at, expires_at, revoked_at, revoked_by,
         rate_limit_per_min, ip_allowlist JSON)
api_key_rate(key_id, window_start, count)          -- composite PK (key_id, window_start)
webhook_endpoints(id, url, events JSON, secret_hash, active, created_by, created_at,
                  last_status, failure_count)
webhook_deliveries(id, endpoint_id FK, event, payload_ref, status, attempts, response_code,
                   duration_ms, created_at)
users.is_service BOOLEAN DEFAULT FALSE              -- one row per install for API traffic
```

No existing table changes except the additive `users.is_service` column. `audit_logs` needs nothing new: a key write
logs `user_id` = service principal and `username` = `api_key:<name>`.

---

## 11. Implementation plan (after approval)

| Phase | Work | Files | Tests |
| --- | --- | --- | --- |
| 1 | Key model + hashing + `require_scope` dependency + owner-only key management endpoints (`/api/settings/api-keys`) | `models/system_audit.py` (or a new `models/api_keys.py`), `core/api_keys.py`, `modules/platform/api/api_keys.py`, migration | `test_api_keys.py`: create, show-once, hash stored, revoke, expire, scope deny, branch deny, deny list |
| 2 | `/api/v1` read routers reusing existing queries (thin adapters, no duplicated business logic) | `modules/*/api/v1_*.py` or one `modules/public_api/` package | `test_api_v1_read.py` per resource + pagination parity with the app |
| 3 | Rate limiter | `core/api_rate.py`, migration part of phase 1 | `test_api_rate_limit.py` incl. multi-worker simulation |
| 4 | Webhooks: endpoint CRUD, signer, dispatcher, retries | `modules/platform/webhooks.py`, a worker thread started in `main.py` lifespan | `test_webhooks.py`: signature, retry schedule, disable after 20 failures |
| 5 | Docs for integrators | `docs/product/public-api.md` (usage) | — |

Rough effort: phases 1-2 are the bulk (about 3-4 focused days), 3 is half a day, 4 is 1-2 days. Everything is additive;
no existing route changes behaviour.

---

## 12. Decisions needed from the owner

| # | Question | Recommendation |
| --- | --- | --- |
| D-02a | Do we ship a public API at all in this cycle? | Yes, read-only v1. It is the cheapest answer to the accounting and storefront requests, and two competitors already sell it. |
| D-02b | Key acts as its creator, or as a dedicated service principal? | Service principal (§4.3). One over-broad key should not equal an owner session. |
| D-02c | Which scopes exist in v1? | The read set in §5, with `finance:read` off by default and no `hr:*` at all. |
| D-02d | Writes in v1.1: allow a storefront to create a sale? | Only with `Idempotency-Key` required, `sales:write` scope, and a per-key branch binding. |
| D-02e | Default rate limit | 120/min per key. |
| D-02f | Who can create keys | Owner role only. A pharmacist cannot mint a key that reads finance. |
| D-02g | Do we ever expose payroll or employee data over the API? | No. Payroll leaves the system as a PDF or an Excel export, not an API. |

---

## 13. Open questions for engineering

1. Does the service principal show up anywhere in the UI (for example in "who is on now" or the employee list)? It must
   not — it is not a person. Filter `is_service` in every employee-facing list and in session views.
2. Should `GET /api/v1/health` require a key? Recommendation: yes, to keep the public surface uniform; the existing
   unauthenticated `/api/health` stays for the desktop shell's probe.
3. Do webhooks run in the API process or in a sidecar thread? Recommendation: a single worker thread in the API
   process, guarded so multi-worker deployments do not double-send (a `webhook_deliveries` unique row per event).
4. How do we version the receipt PDF renderer for integrations that archive receipts? Recommendation: pin the renderer
   version in the response header, not in the path.

Nothing in this document has been implemented. Once the owner answers §12, phase 1 becomes an issue with the
migration and the tests named above.
