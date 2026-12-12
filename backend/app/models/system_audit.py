from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Numeric,
    Boolean,
    Date,
    DateTime,
    Text,
    ForeignKey,
    CheckConstraint,
    Index,
    event,
    text,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.core import clock
from app.core import db_constraints
from app.models.base import Money, Price, local_now


class Notification(Base):
    __tablename__ = "notifications"
    # One UNREAD alert per (branch, dedupe_key), enforced at the database too: the app's check cannot see a second
    # worker's insert, and two workers scanning at the same moment wrote the same alert twice (#2423). The index covers
    # unread rows only, because a read alert that is still true is raised again - a plain unique index would refuse it.
    # The key is per producer, not per title: two failed logins for two accounts are two things to look at, so their
    # keys differ and neither row is swallowed by the other.
    __table_args__ = (Index("ux_notifications_unread_alert", text("coalesce(branch_id, -1)"), "dedupe_key",
                            unique=True, sqlite_where=text("is_read = 0"), postgresql_where=text("is_read = false")),)

    id = Column(Integer, primary_key=True, index=True)
    # what makes two alerts "the same alert" for the unread index: "login_failed:admin", "low_stock:<branch>:..." etc.
    # NULL means "no dedupe" - a plain insert that can never collide.
    dedupe_key = Column(String(200), nullable=True)
    title_en = Column(String(180), nullable=False)
    title_ar = Column(String(180), nullable=False)
    message_en = Column(String(400), nullable=False)
    message_ar = Column(String(400), nullable=False)
    category = Column(String(40), default="system")
    severity = Column(String(20), default="info")
    is_read = Column(Boolean, default=False)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    created_at = Column(DateTime, default=local_now, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id", ondelete="RESTRICT"), nullable=True)  # the acting user's branch when it happened
    username = Column(String(60), default="system")
    action = Column(String(80), nullable=False, index=True)
    entity_type = Column(String(60), default="")
    entity_id = Column(String(60), default="")
    details = Column(Text, default="")
    ip_address = Column(String(60), default="127.0.0.1")
    severity = Column(String(20), default="info")
    created_at = Column(DateTime, default=local_now, index=True)
    # Tamper evidence: HMAC-SHA256 of this row chained to the previous row's hash, keyed with the
    # server secret (app.core.audit_integrity). NULL on rows written before migration 0020 (legacy).
    entry_hash = Column(String(64), nullable=True)


class AuditChainState(Base):
    """Single-row table (id=1) holding the current audit chain tip. Writers take the row with
    SELECT ... FOR UPDATE so concurrent processes extend the chain one at a time."""
    __tablename__ = "audit_chain_state"

    id = Column(Integer, primary_key=True)
    tip = Column(String(64), nullable=False)
    updated_at = Column(DateTime, default=local_now)
    # Sealed chain-state (migration 0062): the number of sealed rows the tip covers and an
    # HMAC over (tip, sealed_count). Without these, an attacker with SQL access could delete
    # the newest audit rows and rewind tip to the new tail's own stored hash undetected.
    sealed_count = Column(Integer, nullable=True)
    mac = Column(String(64), nullable=True)


class LoginThrottle(Base):
    __tablename__ = "login_throttle"

    key = Column(String(190), primary_key=True)
    failures = Column(Integer, default=0)
    last_failure = Column(Float, default=0.0)


class RevokedToken(Base):
    """Denylist of access tokens ended by logout, keyed by the token's jti. A row is only needed
    until the token would have expired anyway, so expired rows are purged."""
    __tablename__ = "revoked_tokens"

    jti = Column(String(64), primary_key=True)
    expires_at = Column(Float, nullable=False, index=True)


class IdempotencyKey(Base):
    """A money-moving POST that already ran, so a double submit or a retry replays the stored answer
    instead of recording the payment twice. Scoped per user; rows expire (expires_at)."""
    __tablename__ = "idempotency_keys"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    key = Column(String(120), nullable=False)
    method = Column(String(8), default="POST")
    path = Column(String(200), nullable=False)
    body_hash = Column(String(64), nullable=False)
    status_code = Column(Integer, nullable=True)  # null while the first request is still running
    response_body = Column(Text, nullable=True)
    content_type = Column(String(80), default="application/json")
    created_at = Column(DateTime, default=local_now)
    expires_at = Column(DateTime, nullable=False, index=True)

    __table_args__ = (Index("uq_idempotency_user_key", "user_id", "key", unique=True),)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key = Column(String(80), primary_key=True)
    value = Column(Text, default="")


def _trgm_search_ddl(target, connection, **kw):
    """Fresh PostgreSQL installs get the search indexes once both tables exist (existing ones use migration 0006)."""
    if connection.dialect.name == "postgresql":
        from app.shared import search_indexes
        names = set(sa_inspect(connection).get_table_names())
        if set(search_indexes.TRGM_COLUMNS) <= names:
            search_indexes.create_all(connection)
            # Functional fold indexes too (existing installs get them from migration
            # 0057_fold_search_indexes); without these the rig and fresh installs
            # sequential-scan folded Arabic search conditions.
            search_indexes.create_fold_all(connection)


event.listen(Base.metadata, "after_create", _trgm_search_ddl)
