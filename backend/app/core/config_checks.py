"""Startup checks that warn about unsafe production settings. Pure functions, no database needed."""


def deployment_warnings(is_sqlite: bool, demo_enabled: bool, cors_origins: list[str]) -> list[str]:
    out: list[str] = []
    if not is_sqlite and demo_enabled:
        out.append(
            "PHARMACORE_DEMO_DATA is on while using a PostgreSQL database: the demo accounts "
            "(admin/admin123 and others) have known passwords. Set PHARMACORE_DEMO_DATA=0 for a real pharmacy."
        )
    if not is_sqlite and cors_origins and all(o.startswith("http://localhost") or o.startswith("http://127.0.0.1") for o in cors_origins):
        out.append("PHARMACORE_CORS_ORIGINS only lists local addresses on a PostgreSQL deployment: set it to your real https address.")
    if "*" in cors_origins:
        out.append("PHARMACORE_CORS_ORIGINS contains *: any website can call this API from a user's browser. List only your real https address.")
    return out


WEAK_VALUES = {"admin123", "password", "changeme", "change-me", "secret", "12345678", "a-long-random-string", "choose-a-strong-password", "pharma123", "cash123", "inv123", "shift123", "deliver123"}


def api_docs_enabled(docs_env: str | None, strict_env: str | None) -> bool:
    """Whether /docs, /redoc and /openapi.json are served. PHARMACORE_API_DOCS=1/0 decides when set to a clear value;
    otherwise they are on for development and off when PHARMACORE_STRICT_CONFIG is on (production)."""
    value = (docs_env or "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return not strict_enabled(strict_env)


def strict_enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def secret_key_problem(secret_key_env: str) -> str | None:
    """'missing', 'weak' or None for the configured signing key. Returns a verdict word, never the key itself,
    so logs and reports built from it can never carry the secret."""
    key = (secret_key_env or "").strip()
    if not key:
        return "missing"
    if len(key) < 32 or key.lower() in WEAK_VALUES:
        return "weak"
    return None


def admin_password_problem(admin_password_env: str) -> bool:
    """True when a configured admin password is weak. Returns only the verdict, never the password."""
    pwd = (admin_password_env or "").strip()
    return bool(pwd) and (len(pwd) < 10 or pwd.lower() in WEAK_VALUES)


def blocking_config_errors(
    is_sqlite: bool,
    demo_enabled: bool,
    secret_key_issue: str | None,
    admin_password_weak: bool,
    log_level: str,
    strict: bool,
) -> list[str]:
    """Problems that stop the server from starting when PHARMACORE_STRICT_CONFIG=1.
    Off by default so an existing deployment never fails to boot after an update; switch it on once
    the checklist in docs/production-checklist.md is satisfied. Takes verdicts (from secret_key_problem /
    admin_password_problem), not the secrets themselves: its messages are printed and logged, so no secret
    value may ever flow through here."""
    if not strict:
        return []
    out: list[str] = []
    if secret_key_issue == "missing":
        out.append("PHARMACORE_SECRET_KEY is not set: set a fixed random value (32+ characters) so logins survive restarts and every worker signs with the same key.")
    elif secret_key_issue == "weak":
        out.append("PHARMACORE_SECRET_KEY is too short or a placeholder: use 32+ random characters.")
    if demo_enabled:
        out.append("PHARMACORE_DEMO_DATA is on: the demo accounts have known passwords. Set PHARMACORE_DEMO_DATA=0.")
    if admin_password_weak:
        out.append("PHARMACORE_ADMIN_PASSWORD is weak (under 10 characters or a known default).")
    if (log_level or "").strip().upper() == "DEBUG":
        out.append("PHARMACORE_LOG_LEVEL=DEBUG is on: debug logs can contain request details. Use INFO.")
    return out
