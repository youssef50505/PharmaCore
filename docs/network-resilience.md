# Client network resilience: findings and decisions

Scope: `frontend/src/api.ts` (shared fetch), `useSubmitGuard`, non-teammate pages.

## Problems found (each reproduced by a test or in a real browser first)

| Problem | Evidence | Fix |
|---|---|---|
| No timeout: a dead connection left the screen loading forever | `api.resilience.test.ts` (fake timers) | 30s reads, 60s writes, 120s uploads, Arabic message |
| A write that timed out gave no hint it may have been saved | same | Message says the operation may have been recorded, check the list before repeating |
| Caller abort (leaving a screen) was reported as "connection problem" | test | `AbortError` is rethrown, pages ignore it |
| Stale response overwrote newer data (Reports analytics: change range/branch fast, older slow answer wins; no cleanup) | `ReportsPage.cancel.test.tsx` | `AbortController` in the effect cleanup |
| Double click on "Confirm payment" sent two supplier payments | Playwright, delayed route: 2 POSTs, 2 toasts before; 1 after | `useSubmitGuard` on Suppliers save/PO/receive/pay/return |
| Validation list detail shown as raw JSON; broken JSON on 200 crashed with an English parser error | tests | readable join / Arabic message |
| `apiDownload` had English errors, no network handling, ignored 401 | tests | Arabic errors, 401 signs out like `apiRequest` |
| Gateway 502/503/504 on a read failed at once | test | one retry after 600ms, reads only |

## Round 2 (audit of the remaining owned pages)

- Branches stock transfer: double click sent 2 transfers (Playwright, delayed route: 2 POSTs before, 1 after; screenshots attached to the PR). Guard added to Branches (add branch, transfer), Employees (create, salary, edit, leave, attendance correction, permissions) and Security (create backup).
- Hours page: changing the month or leaving the screen now cancels the older requests (`HoursPage.cancel.test.tsx` failed before the fix).
- Already guarded and left alone: Finance (`saving` state), Shifts, Advances, Rota.
- Not changed yet: effect cleanup on Notifications, Settings, Finance, Shifts, Rota, Advances (same pattern, lower risk: no fast-changing filter that races). Teammate pages: see `docs/teammate-handoff.md`.

## Decisions and why

- Timeouts use our own `AbortController` plus a timer, merged with the caller's signal. `AbortSignal.timeout()` is simpler, but a caller signal would need `AbortSignal.any`, which is newer than our browser baseline, and we need to tell timeout from caller abort. (MDN: AbortSignal.timeout, AbortSignal.any)
- Only idempotent reads are retried automatically (RFC 9110: safe and idempotent methods may be repeated after a communication failure; POST may not). The API has no `Idempotency-Key` support (IETF draft-ietf-httpapi-idempotency-key-header is still a draft), so a blind POST retry could record a payment twice. Writes get the guard and the warning message instead.
- Effects cancel their request in cleanup (react.dev "Synchronizing with Effects" and "You might not need an effect": fetching section; ignore or abort stale responses).
- Not changed, open: other pages still lack effect cleanup (same pattern as Reports). The server-side dedupe window exists for advances only; supplier payments and PO receive have no server dedupe. Server idempotency keys would be the real fix, needs a backend change: tell the owner before doing it.

## Sources

- https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/timeout_static
- https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Idempotency-Key
- https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/
- https://react.dev/learn/synchronizing-with-effects
- https://react.dev/learn/you-might-not-need-an-effect
- https://web.dev/articles/fetch-api-error-handling

## Local gate note

`tests/test_system_status.py::test_migration_states` fails on plain `origin/main` too (migration list now includes 0002), not related to this change.

## Round 3: effect cleanup (stale responses)

Problem: pages started fetches in effects and never cancelled them. Leaving a screen, or changing a filter quickly, let an old response land after a newer one (stale data) or set state on an unmounted screen.

Decision: `useAbortSignal()` returns `next()`, which aborts the previous request and aborts on unmount. `useMountSignal()` covers one-time lookups. Applied to Notifications, Settings, Finance (and its DailyClosing panel), Shifts, Rota and Advances. AbortError is ignored, not shown to the user. Test: `PagesCancel.test.tsx` fails if a page leaves an un-aborted request after unmount.

Left alone: AppContext's global unread-count refresh (shared app state, outside this change).

Sources: react.dev "Synchronizing with Effects" (fetching, cleanup, ignore stale results); MDN AbortController.
