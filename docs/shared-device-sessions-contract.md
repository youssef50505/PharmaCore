# عقد API: الحضور من جلسات الجهاز المشترك (Lane A)

الفكرة: صيدلية ممكن يبقى فيها جهاز واحد. كل واحد يسجل دخول عليه، وساعاته تتحسب من جلسته الفعلية.
دخول = حضور، خروج / تبديل / قفل بسبب الخمول = انصراف. كل ده شغال بس لما الإعداد `shared_device_mode = true`. لو مقفول، النظام شغال زي ما هو (زر الحضور اليدوي).

Status: contract v1. Implemented in PR `feat/session-attendance-core`.

## Data model

### `work_sessions` (new table)
One row = one continuous counted interval of one person on one device.

| column | type | meaning |
| --- | --- | --- |
| id | int pk | session id (`sid` claim in the JWT) |
| user_id | fk users | who is working |
| branch_id | fk branches | |
| device_id | varchar(80) | from header `X-Device-Id` (default `"default"`) |
| started_at | datetime | login / switch-in / unlock time |
| last_activity_at | datetime | updated by every authenticated request and by `POST /api/sessions/heartbeat` |
| ended_at | datetime null | null while open |
| counted_end | datetime null | where counting stopped (may be earlier than ended_at for idle / forgotten) |
| status | varchar(12) | `open`, `locked`, `closed` |
| start_reason | varchar(20) | `login`, `switch`, `unlock` |
| end_reason | varchar(20) null | `logout`, `switch`, `lock`, `idle_timeout`, `forgotten`, `forced`, `shift_close` |
| needs_review | bool | true when auto-closed as forgotten; owner/manager should correct (Lane E) |
| created_by_audit | - | every open/close writes an AuditLog row (see below) |

`attendance` gets two new nullable columns (auto-migrated):
- `source` varchar(12) default `manual` (`manual` or `session`)
- `session_id` int null (fk work_sessions)

Each session segment, clipped per calendar day, is mirrored as its OWN `attendance` row with `source=session`: `check_in` = segment start, `check_out` = counted end (null while open), `work_date` = that day. So the existing attendance report, overtime, payroll export (#42 #43 #45) already sum the right hours with no change (they sum rows per day), and breaks between sessions are not counted. A session crossing midnight gives two rows (one per date). Rows are rebuilt from sessions by `sync_attendance` (idempotent), so session corrections flow through. Manual rows (`source=manual`) are never touched by sync.

## Settings (system_settings keys, string values)
| key | default | owner of UI |
| --- | --- | --- |
| `shared_device_mode` | `false` | G |
| `session_idle_lock_minutes` | `10` | G / C (client lock timer, also server idle close) |
| `session_idle_grace_minutes` | `2` | counted past last activity when closed for idle |
| `session_max_hours` | `14` | longer open session is treated as forgotten logout |

## Endpoints
All need a Bearer token. Errors are JSON `{detail}`.

- `POST /api/auth/login` (existing) adds, when mode is on: response `session: {id, started_at, device_id}` and the JWT contains `sid`. Login does NOT close other people's sessions (several people can be on at once, e.g. a delivery guy and a cashier). If the same user already has an open (still active) session on the same device, that session CONTINUES (same `session.id`, no new row). A login of the same user on ANOTHER device closes his session on the first device, so one person is never counted twice at the same time. Stale sessions are swept before the login.
- `POST /api/auth/logout` -> `{status:"closed", session: {...}}`. Closes the current session (`logout`). Safe to call twice.
- `POST /api/sessions/heartbeat` -> `{status, idle_lock_minutes, server_time}`. Call on user activity (throttle to ~30s on the client).
- `POST /api/sessions/lock` body `{last_activity_at?}` -> closes counted time (`lock`; counted_end = min(now, last_activity_at + grace) if given). Session status becomes `locked`; the JWT is rejected (401 `session_locked`) until unlock.
- `POST /api/sessions/unlock` body `{username, password?|pin?}` (the same user) -> new session (`unlock`) and new token. Credential check: password now; B's PIN check plugs in via `session_hooks`.
- Switch: endpoint is owned by Lane B: `POST /api/auth/switch` (PIN/password check, rate limit, returns login shape + `switched_from`). It calls `sessions.switch_session(db, from_user, to_user, device_id, request)` which closes the old session (`switch`) and opens the new one in ONE transaction, and the response includes `session`. Lane A does not expose its own switch endpoint. B's `session_hooks.on_login/on_switch/on_logout` registry: A registers implementations that call `open_session` / `switch_session` / `close_session`. Same signatures as B proposed.
- `GET /api/sessions/current` -> `{mode, device_id, on_now:[{session_id,user_id,name_ar,name_en,role,started_at,last_activity_at,status,minutes_so_far}], me:{session_id,...}|null}`. Owner/shift manager see everyone; other roles see only the active person on the device and themselves (names without hours of others). Delivery sees only itself.
- `GET /api/sessions?user_id=&date_from=&date_to=` -> session rows with hours. Owner (all), shift manager (own branch), everybody else only own rows (delivery too).
- Corrections of forgotten sessions: `POST /api/sessions/{id}/correct` body `{ended_at, reason?}` (Lane E, `session_hours.py`; Lane A has no /close endpoint). Owner/shift manager: closes a forgotten session at a given time, audit `SESSION_CORRECTED`, clears `needs_review`. Lane E UI: Hours page review section; existing `PUT /api/attendance/{id}` is for manual rows only and answers 409 for session rows.

## Server rules
1. Auto-close sweeper runs lazily on login, `/api/sessions/*`, `/api/attendance*` and the sync call, no background thread:
   - open session with `now - last_activity_at > session_idle_lock_minutes` -> closed `idle_timeout`, counted_end = last_activity_at + grace.
   - open session longer than `session_max_hours` with no activity -> `forgotten`, `needs_review = true`.
2. Hours never exceed `now`. Open sessions count until now.
3. Token whose `sid` is closed/locked -> 401 `session_closed` / `session_locked` (only when mode is on; tokens without `sid` keep working = old behaviour).
4. Audit actions (AuditLog): `SESSION_OPENED`, `SESSION_CLOSED`, `SESSION_SWITCHED`, `SESSION_LOCKED`, `SESSION_UNLOCKED`, `SESSION_AUTO_CLOSED`, `SESSION_CORRECTED`. Details carry session id, reason, device.
5. `POST /api/attendance/toggle` answers 409 `attendance_managed_by_sessions` when mode is on.

## Helpers other lanes can import (`app/sessions.py`)
- `get_active_session(db, user_id, device_id=None) -> WorkSession | None`
- `open_session(db, user, device_id, reason, request=None) -> WorkSession`
- `switch_session(db, from_user, to_user, device_id, request=None) -> WorkSession`
- `close_session(db, session, reason, at=None, counted_end=None, actor=None)`
- `session_for_request(request, db)` -> the WorkSession of the current token (None when mode off). Lane D stamps `sales.session_id` from this.
- `sync_attendance(db, session)`; `sessions_minutes(db, user_id, start, end)`.
- `shared_mode_on(db) -> bool`, `session_settings(db) -> dict`.

## Notes (PR2)
- `GET /api/sessions` returns `{sessions:[...], total_minutes}`.
- Logout twice: second call answers 200 `{status:"already_closed"}`; any other endpoint with that token answers 401 `session_closed` (or `session_locked`).
- Audit: A emits `SESSION_*`. Lane B's switch endpoint also writes `USER_SWITCH`; filter on both. Extra: `SESSION_UNLOCK_DENIED` (someone tried to unlock another person's lock screen).
- `session_for_request` returns the session whatever its status; stamp sales only when `status == "open"`.
- Mirrored attendance rows are rebuilt on every sync, so their ids change. Do not deep-link them; use `session_id`.
- Segment ending exactly at 00:00 produces no row on the next day.
- Corrections: `POST /api/sessions/{id}/correct` (Lane E). `PUT /api/attendance/{id}` answers 409 `session_row_use_sessions_correct` for session rows.

## Known limit: activity is reported by the browser

The idle lock and the lock-time `last_activity_at` come from the client (heartbeats and the value sent on lock). The server bounds them (never before the session start, never after now, forgotten sessions are flagged `needs_review`), but a modified client could claim activity it did not have and so inflate counted hours. Detecting real activity on the server is not done on purpose; the owner reviews unusual hours in the session reports.
