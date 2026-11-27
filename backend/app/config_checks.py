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
    return out
