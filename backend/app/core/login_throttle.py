"""Login throttling: how long a guesser waits, and where the counts live.

Per username and client IP (strict) plus per username across all IPs (loose, capped at a minute), so a
spread-out guesser is still slowed while a few wrong tries elsewhere can never lock the real owner out.
The counters are rows in `login_throttle`, shared by every worker, and stale ones are dropped on a purge.
"""
import math
import time

from sqlalchemy import case, update
from sqlalchemy.exc import IntegrityError

from app.core import database as database_state
# the session factory is read from app.core.database where it is used, never bound here by name: a test that
# points the app at its own database rebinds that module (tests/test_concurrency_races.py), and a by-name
# import kept this file reading the database it was imported with

from app.core.errors import ApiError
from app.models import LoginThrottle

LOGIN_FREE_TRIES = 5
LOGIN_BASE_DELAY = 15
LOGIN_MAX_DELAY = 300
LOGIN_FORGET_AFTER = 900


# Account-wide guard (all IPs together) for one username. Much looser and capped at one minute, so
# a guesser spread over many addresses is still slowed, but a few wrong tries from somewhere else
# can never lock the real owner out (they sign in from their own IP with its own counter).
LOGIN_USER_FREE_TRIES = 20
LOGIN_USER_BASE_DELAY = 15
LOGIN_USER_MAX_DELAY = 60


# Address-wide guard (every username from one client address). The two keys above never fire for a
# guesser who walks a list of names: each name gets its own free tries, and the account-wide key only
# counts failures for names that exist. This one counts every failure from one address, so spraying
# a user list from one host is slowed after a hundred tries, and one host cannot keep the server busy
# on PBKDF2 either - an attempt against an unknown name still costs a full 600k-iteration hash.
# Deliberately generous: a whole pharmacy can sit behind one address, and a successful login never
# clears this counter (see clear_login_throttles), so the free allowance has to absorb a normal
# working day of typos. The cap is two minutes: slowed, never locked out.
LOGIN_IP_FREE_TRIES = 100
LOGIN_IP_BASE_DELAY = 10
LOGIN_IP_MAX_DELAY = 120


def _delay_for(failures: int, free: int | None = None, base: int | None = None, cap: int | None = None) -> int:
    free = LOGIN_FREE_TRIES if free is None else free
    base = LOGIN_BASE_DELAY if base is None else base
    cap = LOGIN_MAX_DELAY if cap is None else cap
    if failures < free:
        return 0
    return min(base * (2 ** min(failures - free, 20)), cap)


def client_ip_of(request) -> str:
    return request.client.host if request is not None and getattr(request, "client", None) else "local"


def login_keys(username: str, request) -> list[tuple[str, tuple[int, int, int]]]:
    """Throttle keys for a password login: the strict one is per username AND client IP, the loose
    one is per username across all IPs, and the address-wide one is per client IP across all
    usernames. Each comes with its (free tries, base, cap)."""
    u = username.strip().lower()
    ip = client_ip_of(request)
    return [
        (f"login:{u}|{ip}", (LOGIN_FREE_TRIES, LOGIN_BASE_DELAY, LOGIN_MAX_DELAY)),
        (f"loginall:{u}", (LOGIN_USER_FREE_TRIES, LOGIN_USER_BASE_DELAY, LOGIN_USER_MAX_DELAY)),
        (f"loginip:{ip}", (LOGIN_IP_FREE_TRIES, LOGIN_IP_BASE_DELAY, LOGIN_IP_MAX_DELAY)),
    ]


def check_login_throttles(keys):
    for key, (free, base, cap) in keys:
        check_login_rate_limit(key, free, base, cap)


def record_failed_logins(keys):
    for key, _ in keys:
        record_failed_login(key)


def clear_login_throttles(keys):
    """A correct password clears this account's counters. The address-wide counter is left to expire
    on its own: clearing it on any success would let one valid account reset the address between
    guesses, which is the whole point of the key."""
    for key, _ in keys:
        if key.startswith("loginip:"):
            continue
        clear_failed_logins(key)


def check_login_rate_limit(key: str, free: int | None = None, base: int | None = None, cap: int | None = None):
    now = time.time()
    with database_state.SessionLocal() as db:
        row = db.get(LoginThrottle, key)
        if not row:
            return
        if now - row.last_failure > LOGIN_FORGET_AFTER:
            db.delete(row)
            db.commit()
            return
        delay = _delay_for(row.failures, free, base, cap)
        wait = delay - max(0.0, now - row.last_failure)
        if wait > 0:
            secs = max(1, math.ceil(wait))
            raise ApiError(
                429, "login_throttled",
                f"Too many failed attempts. Try again in {secs} seconds.",
                headers={"Retry-After": str(secs)},
            )


_last_purge = 0.0
LOGIN_PURGE_EVERY = 60


def purge_stale_throttle_rows(now: float | None = None, force: bool = False) -> int:
    """Delete throttle rows nobody will read again. Without this, spraying random usernames
    adds one row per name that is never removed (a row is only dropped when the same key is
    checked again). Runs at most once a minute per process. Returns the rows removed."""
    global _last_purge
    now = time.time() if now is None else now
    if not force and now - _last_purge < LOGIN_PURGE_EVERY:
        return 0
    _last_purge = now
    with database_state.SessionLocal() as db:
        n = db.query(LoginThrottle).filter(LoginThrottle.last_failure < now - LOGIN_FORGET_AFTER).delete(synchronize_session=False)
        db.commit()
        return n


def record_failed_login(key: str):
    """Count one failed attempt. The increment is a single UPDATE, so two PostgreSQL workers
    can never both read N and write N+1 (issue #183)."""
    now = time.time()
    purge_stale_throttle_rows(now)
    with database_state.SessionLocal() as db:
        stmt = (
            update(LoginThrottle)
            .where(LoginThrottle.key == key)
            .values(
                failures=case(
                    (LoginThrottle.last_failure < now - LOGIN_FORGET_AFTER, 1),
                    else_=LoginThrottle.failures + 1,
                ),
                last_failure=now,
            )
        )
        if db.execute(stmt).rowcount == 0:
            db.add(LoginThrottle(key=key, failures=1, last_failure=now))
        try:
            db.commit()
        except IntegrityError:
            # A concurrent first failure created the row between our UPDATE and INSERT;
            # count ours on top of it, still atomically.
            db.rollback()
            db.execute(stmt)
            db.commit()


def failed_login_count(key: str) -> int:
    """Current consecutive-failure count for a throttle key (0 when forgotten or unknown)."""
    with database_state.SessionLocal() as db:
        row = db.get(LoginThrottle, key)
        if row is None or time.time() - row.last_failure > LOGIN_FORGET_AFTER:
            return 0
        return row.failures


def clear_failed_logins(key: str):
    """Forget a throttle key. For a plain username key ("login:<name>") this also clears its
    per-IP rows ("login:<name>|<ip>") and the account-wide row ("loginall:<name>")."""
    with database_state.SessionLocal() as db:
        q = db.query(LoginThrottle).filter(LoginThrottle.key == key)
        if key.startswith("login:") and "|" not in key:
            name = key[len("login:"):]
            esc = name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            q = db.query(LoginThrottle).filter(
                (LoginThrottle.key == key)
                | (LoginThrottle.key == f"loginall:{name}")
                | LoginThrottle.key.like(f"login:{esc}|%", escape="\\")
            )
        if q.delete(synchronize_session=False):
            db.commit()
