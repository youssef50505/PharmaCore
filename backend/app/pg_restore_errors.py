"""Reading pg_restore's stderr. Pure functions, no database, shared by the app and scripts/pg_restore_drill.py.

pg_restore keeps going after an error and exits 1 with "errors ignored on restore: N". The last stderr line
is then that generic warning, which hides the statement that failed, so callers use these helpers to see it.
"""

# Statements that may fail without making a restore a failure:
# - COMMENT ON EXTENSION: a non-superuser cannot comment on plpgsql.
# - SET transaction_timeout: pg_dump 17+ writes it, an older server does not know the setting (seen in CI:
#   client tools 17, server 16). It is a session setting, so skipping it loses no data.
HARMLESS_COMMANDS = ("COMMENT ON EXTENSION", "Command was: SET transaction_timeout")


def restore_errors(stderr: str) -> list[str]:
    """One entry per failed statement: the pg_restore error line plus the 'Command was' line that follows."""
    out: list[str] = []
    for line in stderr.splitlines():
        if line.startswith("pg_restore: error:"):
            out.append(line.strip())
        elif line.startswith("Command was:") and out:
            out[-1] += " | " + line.strip()[:300]
    return out


def real_restore_errors(stderr: str) -> list[str]:
    """The failed statements that are NOT known harmless ones."""
    return [e for e in restore_errors(stderr) if not any(h in e for h in HARMLESS_COMMANDS)]


def restore_failure(returncode: int, stderr: str) -> str | None:
    """None when the restore is acceptable, else a message naming the real failing statements."""
    if returncode == 0:
        return None
    errors = restore_errors(stderr)
    real = real_restore_errors(stderr)
    if errors and not real:
        return None
    shown = real or ((stderr or "").strip().splitlines()[-1:] or ["unknown error"])
    return "pg_restore failed: " + " ;; ".join(shown[:3])
