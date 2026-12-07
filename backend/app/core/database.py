import os
import sys
import threading
from pathlib import Path
from app.core.envvars import env_int
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base


def _resolve_base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


BASE_DIR = _resolve_base_dir()
DATA_DIR = Path(os.getenv("PHARMACORE_DATA_DIR") or (BASE_DIR / "data"))
BACKUP_DIR = Path(os.getenv("PHARMACORE_BACKUP_DIR") or (BASE_DIR / "backups"))
for _d in (DATA_DIR, BACKUP_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # read-only filesystem (e.g. Vercel serverless)

DB_PATH = DATA_DIR / "pharmacore.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DB_PATH.as_posix()}")

IS_SQLITE = DATABASE_URL.startswith("sqlite")
def engine_options(is_sqlite: bool) -> dict:
    """Engine settings. PostgreSQL gets bounded connects and a recycled pool so a database restart,
    a failover or an idle-killing firewall costs one retry instead of a wedged request: pool_pre_ping
    replaces dead connections, pool_recycle retires old ones, connect_timeout and pool_timeout stop
    a request from hanging forever when the database is down. Tunable by environment variable."""
    if is_sqlite:
        return {"connect_args": {"check_same_thread": False, "timeout": 30}, "pool_pre_ping": True}
    return {
        "connect_args": {"connect_timeout": env_int("PHARMACORE_DB_CONNECT_TIMEOUT", 10, minimum=1)},
        "pool_pre_ping": True,
        "pool_recycle": env_int("PHARMACORE_DB_POOL_RECYCLE", 1800, minimum=1),
        "pool_size": env_int("PHARMACORE_DB_POOL_SIZE", 20, minimum=1),
        "max_overflow": env_int("PHARMACORE_DB_MAX_OVERFLOW", 40, minimum=0),
        "pool_timeout": env_int("PHARMACORE_DB_POOL_TIMEOUT", 15, minimum=1),
    }


def worker_thread_budget(pool_size: int, max_overflow: int) -> int:
    """How many request threads may run at once so the connection pool can never deadlock.

    A request holds its own connection and some paths open a second short session while still holding it
    (login throttle, idempotency, session checks). With more threads than the pool can serve twice, every
    pool slot is held by a thread waiting for a second one: nothing moves until pool_timeout, health checks
    queue behind them and a PostgreSQL restart under ~30 busy terminals froze the engine for 30 to 60 seconds
    (found by the 50-terminal drill). Three connections per thread leaves room for a request that nests twice."""
    return max(4, (pool_size + max_overflow) // 3)


engine = create_engine(DATABASE_URL, future=True, **engine_options(IS_SQLITE))

def reset_sqlite_snapshot_on_checkout(dbapi_connection, connection_record, connection_proxy):
    """Roll the raw driver connection back before it is handed to a new request. Defined on
    every backend so tests can import it; only attached to the engine when the database is
    SQLite. pysqlite's legacy implicit-begin tracking can diverge from the connection's real
    transaction state, leaving a pooled connection frozen on an old WAL snapshot: post-commit
    reads then miss just-written rows (intermittent create-then-read 500s, duplicate rows
    after a retry). Rolling back at checkout is a no-op for a clean connection and guarantees
    every request starts on a current snapshot."""
    dbapi_connection.rollback()


if IS_SQLITE:
    event.listen(engine, "checkout", reset_sqlite_snapshot_on_checkout)

# Process-wide write lock for SQLite atomic sections (PostgreSQL relies on SELECT FOR UPDATE)
WRITE_LOCK = threading.RLock()


class _NoopLock:
    def __enter__(self):
        return None

    def __exit__(self, exc_type, exc, tb):
        return False


PROCESS_WRITE_LOCK = WRITE_LOCK if IS_SQLITE else _NoopLock()

def sqlite_synchronous_mode() -> str:
    """FULL by default. In WAL mode synchronous=NORMAL cannot corrupt the file on a power cut, but it
    can lose the last committed transactions (a sale already printed and paid is gone after restart),
    because the WAL is not fsynced at commit. A pharmacy till on a cheap PC with no UPS will see power
    cuts, so durability wins over the few ms per commit. PHARMACORE_SQLITE_SYNCHRONOUS=NORMAL restores
    the old behaviour for slow disks."""
    mode = os.getenv("PHARMACORE_SQLITE_SYNCHRONOUS", "FULL").strip().upper()
    return mode if mode in {"OFF", "NORMAL", "FULL", "EXTRA"} else "FULL"


def set_sqlite_pragma(dbapi_connection, connection_record):
    """Per-connection SQLite tuning. Defined on every backend so tests can import it; it is only
    attached to the engine when the database is SQLite."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.execute(f"PRAGMA synchronous={sqlite_synchronous_mode()}")
    cursor.execute("PRAGMA cache_size=-64000")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.execute("PRAGMA mmap_size=268435456")
    cursor.close()


if IS_SQLITE:
    event.listen(engine, "connect", set_sqlite_pragma)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# The one closed-period guard: a row dated inside a month the owner closed cannot be written by any route.
# It lives on the session flush because the journal is derived, so no single function writes an entry.
from app.core import period_guard  # noqa: E402,F401
