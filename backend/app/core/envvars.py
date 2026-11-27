"""Typed readers for PHARMACORE_* environment variables (fail at boot with a message that names the variable)."""
import os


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
