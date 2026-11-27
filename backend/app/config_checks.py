"""Startup checks that warn about unsafe production settings. Pure functions, no database needed."""
import os


def deployment_warnings(is_sqlite: bool, demo_enabled: bool, cors_origins: list[str]) -> list[str]:
    out: list[str] = []
    if not is_sqlite and demo_enabled:
        out.append(
            "PHARMACORE_DEMO_DATA is on while using a PostgreSQL database: the demo accounts "
            "(admin/admin123 and others) have known passwords. Set PHARMACORE_DEMO_DATA=0 for a real pharmacy."
        )
    if not is_sqlite and cors_origins and all(o.startswith("http://localhost") or o.startswith("http://127.0.0.1") for o in cors_origins):
        out.append("PHARMACORE_CORS_ORIGINS only lists local addresses on a PostgreSQL deployment: set it to your real https address.")
    return out


WEAK_VALUES = {"admin123", "password", "changeme", "change-me", "secret", "12345678", "a-long-random-string", "choose-a-strong-password", "pharma123", "cash123", "inv123", "shift123", "deliver123"}


def strict_enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def blocking_config_errors(
    is_sqlite: bool,
    demo_enabled: bool,
    secret_key_env: str,
    admin_password_env: str,
    log_level: str,
    strict: bool,
) -> list[str]:
    """Problems that stop the server from starting when PHARMACORE_STRICT_CONFIG=1.
    Off by default so an existing deployment never fails to boot after an update; switch it on once
    the checklist in docs/production-checklist.md is satisfied."""
    if not strict:
        return []
    out: list[str] = []
    key = (secret_key_env or "").strip()
    if not key:
        out.append("PHARMACORE_SECRET_KEY is not set: set a fixed random value (32+ characters) so logins survive restarts and every worker signs with the same key.")
    elif len(key) < 32 or key.lower() in WEAK_VALUES:
        out.append("PHARMACORE_SECRET_KEY is too short or a placeholder: use 32+ random characters.")
    if demo_enabled:
        out.append("PHARMACORE_DEMO_DATA is on: the demo accounts have known passwords. Set PHARMACORE_DEMO_DATA=0.")
    pwd = (admin_password_env or "").strip()
    if pwd and (len(pwd) < 10 or pwd.lower() in WEAK_VALUES):
        out.append("PHARMACORE_ADMIN_PASSWORD is weak (under 10 characters or a known default).")
    if (log_level or "").strip().upper() == "DEBUG":
        out.append("PHARMACORE_LOG_LEVEL=DEBUG is on: debug logs can contain request details. Use INFO.")
    return out


def env_int(name: str, default: int, minimum: int | None = None) -> int:
    """Parse an integer env var or fail with a message that names it. These are read at import
    time, so a bare ValueError would crash the boot with no hint about which variable is wrong."""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        raise ValueError(f"{name}={raw!r} is not a whole number. Fix it or leave it unset (default {default}).") from None
    if minimum is not None and value < minimum:
        raise ValueError(f"{name}={value} is below the minimum {minimum}. Fix it or leave it unset (default {default}).")
    return value


def env_float(name: str, default: float, minimum: float | None = None) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        raise ValueError(f"{name}={raw!r} is not a number. Fix it or leave it unset (default {default}).") from None
    if minimum is not None and value < minimum:
        raise ValueError(f"{name}={value} is below the minimum {minimum}. Fix it or leave it unset (default {default}).")
    return value
