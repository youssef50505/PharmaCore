"""Audit log tamper evidence.

Every new AuditLog row is sealed with an HMAC-SHA256 over its fields, chained to the previous
row's hash and keyed with the server JWT secret (PHARMACORE_SECRET_KEY or the .secret_key file).
The chain tip lives in the single-row audit_chain_state table, taken with SELECT ... FOR UPDATE
so concurrent writer processes extend the chain one at a time (on SQLite the database write lock
and busy timeout serialize the same way).

What this catches: an attacker who can run SQL against the database (stolen backup, SQL injection
somewhere else, direct file access) but does NOT have the server secret cannot edit, delete or
reorder audit rows without the next verify run flagging it. Deleting the newest rows and rewinding
audit_chain_state.tip to the new tail's own stored hash (forgeable without the secret) is caught
since migration 0062: the state row also carries the sealed-row count and an HMAC over (tip, count)
which the attacker cannot recompute. One residual: wiping every sealed row together with the state
row is indistinguishable from a fresh install. An attacker who also has the secret
key file can re-seal, so on the LAN server the secret should come from the environment, not the
default file next to the database (docs/security/threat-model.md).

Rows written before migration 0020 have entry_hash NULL: verification reports them as "legacy"
and the chain starts at the first sealed row.

The listener is registered after app.core.attribution's before_insert stamp so the session id is
part of the sealed fields (SQLAlchemy fires same-event listeners in registration order).
"""
from __future__ import annotations

import hashlib
import hmac
import json

import sqlalchemy as sa
from sqlalchemy import event

import app.core.attribution  # noqa: F401  (imported first: its stamp must run before our seal)
from app.models.base import local_now
from app.models.system_audit import AuditChainState, AuditLog

GENESIS = "0" * 64
CHAIN_STATE_ID = 1

_SEALED_FIELDS = (
    "user_id", "session_id", "branch_id", "username", "action",
    "entity_type", "entity_id", "details", "ip_address", "severity",
)


def _canonical(target) -> str:
    created = target.created_at if target.created_at is not None else local_now()
    parts = [getattr(target, f) for f in _SEALED_FIELDS]
    parts.append(created.isoformat() if hasattr(created, "isoformat") else str(created))
    return json.dumps(parts, ensure_ascii=True, default=str, separators=(",", ":"))


def compute_entry_hash(prev_tip: str, target) -> str:
    from app.core.security import SECRET_KEY  # lazy: app.core.security imports app.models
    msg = f"{prev_tip}|{_canonical(target)}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def compute_state_mac(tip: str, sealed_count: int) -> str:
    """HMAC over the chain-state pair. The tip alone is forgeable without the secret (its value is
    stored on the last audit row), so the state row seals (tip, sealed_count) together: truncating
    the newest rows and rewinding the tip no longer verifies (D72)."""
    from app.core.security import SECRET_KEY  # lazy
    msg = f"chain-state|{tip}|{sealed_count}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _seal(mapper, connection, target):
    """before_insert on AuditLog: stamp the chained hash and advance the chain tip."""
    if target.created_at is None:
        target.created_at = local_now()
    # Column defaults are applied by the INSERT, after this listener runs. Fill them in first, or
    # the hash covers None while the stored row holds the default and verify reports a mismatch
    # (a bare AuditLog(...) without ip_address/entity_id, like the demo seed row, hit this).
    for col in AuditLog.__table__.columns:
        if col.name in _SEALED_FIELDS and getattr(target, col.name) is None:
            d = col.default
            if d is not None and getattr(d, "is_scalar", False):
                setattr(target, col.name, d.arg)
    state_tbl = AuditChainState.__table__
    state = connection.execute(
        sa.select(state_tbl.c.tip, state_tbl.c.sealed_count)
        .where(state_tbl.c.id == CHAIN_STATE_ID).with_for_update()
    ).first()
    if state is None:
        connection.execute(
            sa.insert(state_tbl).values(id=CHAIN_STATE_ID, tip=GENESIS, sealed_count=0, updated_at=target.created_at)
        )
        tip, sealed_count = GENESIS, 0
    else:
        tip, sealed_count = state.tip, state.sealed_count
        if sealed_count is None:
            # A pre-0062 state row that migration has not backfilled yet: count the sealed rows once.
            sealed_count = connection.execute(
                sa.select(sa.func.count()).select_from(AuditLog.__table__).where(AuditLog.__table__.c.entry_hash.isnot(None))
            ).scalar_one()
    target.entry_hash = compute_entry_hash(tip, target)
    sealed_count += 1
    connection.execute(
        sa.update(state_tbl).where(state_tbl.c.id == CHAIN_STATE_ID)
        .values(tip=target.entry_hash, sealed_count=sealed_count,
                mac=compute_state_mac(target.entry_hash, sealed_count), updated_at=target.created_at)
    )


def verify_audit_chain(db) -> dict:
    """Replay the chain over every sealed row in id order and compare the final tip with the
    chain-state table. Rows without a hash (pre-migration) are counted as legacy and skipped."""
    total = legacy = checked = 0
    first_bad_id = None
    reason = None
    tip = GENESIS
    for row in db.query(AuditLog).order_by(AuditLog.id).yield_per(500):
        total += 1
        if not row.entry_hash:
            legacy += 1
            continue
        checked += 1
        expected = compute_entry_hash(tip, row)
        if not hmac.compare_digest(expected, row.entry_hash):
            first_bad_id = row.id
            reason = "hash_mismatch"
            break
        tip = row.entry_hash
    if first_bad_id is None:
        state_tbl = AuditChainState.__table__
        state = db.execute(
            sa.select(state_tbl.c.tip, state_tbl.c.sealed_count, state_tbl.c.mac).where(state_tbl.c.id == CHAIN_STATE_ID)
        ).first()
        if state is None:
            if checked:
                reason = "chain_state_missing"
        else:
            if checked and not hmac.compare_digest(state.tip, tip):
                reason = "tip_mismatch"
            elif checked and state.mac is None:
                # Migration 0062 seals every state row it finds; a NULL mac on a log that has
                # sealed rows means somebody stripped the seal (NULL-ing mac must not downgrade
                # verification to the forgeable tip-only check).
                reason = "chain_state_unsealed"
            elif state.mac is not None:
                # Sealed chain state (post-0062): the count and the MAC must match the replayed log.
                # An attacker rewinding tip after a tail truncation cannot recompute the MAC.
                count = state.sealed_count if state.sealed_count is not None else 0
                if count != checked or not hmac.compare_digest(state.mac, compute_state_mac(tip, checked)):
                    reason = "chain_state_mismatch"
    return {
        "ok": first_bad_id is None and reason is None,
        "total_rows": total,
        "legacy_rows": legacy,
        "checked_rows": checked,
        "first_bad_id": first_bad_id,
        "reason": reason,
    }


event.listen(AuditLog, "before_insert", _seal)
