# Login throttle and session security review

Scope: `backend/app/security.py` (throttle), `/api/auth/login`, `/api/sessions/unlock`, `/api/auth/switch`, `/api/auth/change-password`, `/api/auth/pin`.

## How it works today
- 5 wrong tries are free, then the wait is 15s, 30s, 60s, 2m, 4m, capped at 5m. It is not a hard lockout.
- Counted per key in the `login_throttle` table, so it holds across workers and restarts.
- Keys: `login:<username lowercase>` (login and unlock share it), `pwchange:<id>`, `pinset:<id>`, `pin:<id>` + `pinip:<ip>` (switch user).
- A correct login clears the key. While waiting, even the right password gets 429 with `Retry-After`.
- Unknown usernames are verified against a dummy hash and throttled the same, so the API does not reveal which usernames exist.

## Tested (new `tests/test_login_throttle_review.py`)
- `Admin`, `ADMIN` and `admin` share one counter.
- Unknown usernames: 5x 401, then 429 with `Retry-After`.
- Wrong current password on change-password is throttled.
- Stale rows are purged, fresh rows are kept, purge runs at most once a minute.

## Fixed in this PR
- `login_throttle` grew by one row for every random username tried, and a row was only removed when the same key was checked again. `record_failed_login` now purges rows older than `LOGIN_FORGET_AFTER` (15 minutes), at most once a minute per process.

## Findings, not changed (owner decision)
1. **Per-username only on login.** One password tried against many usernames never slows down (the switch screen has a per-IP key, login does not). A per-IP key needs the real client IP: behind nginx or Vercel `request.client.host` is the proxy, so every user would share one counter. Do this only after the proxy headers are trusted on purpose.
2. **Lockout by others.** Anyone who knows a username can keep it waiting up to 5 minutes by sending wrong passwords. Accepted trade-off of a delay instead of a hard lock. The owner gets a security notification on the switch screen at the 5th failure, but not on the login screen path (a notification exists for failed logins already, `_notify_failed_login`).
3. **Read-modify-write is not atomic.** Two workers failing the same key at the same moment can count one failure. Harmless at this scale. On Postgres an `UPDATE ... SET failures = failures + 1` would close it.
4. **Token lifetime is 12 hours** (`ACCESS_TOKEN_EXPIRE_HOURS`). Password change bumps `token_version`, which ends all earlier tokens. Shared-device mode adds the idle lock.
