"""The stored `batch_price` policy is rewritten to `default_price` (#2347).

The retired policy is refused by the settings API and translated on read, so a shop that still carries
`pricing_policy = batch_price` in its table charges the medicine's price. But the row itself still says `batch_price`,
and that is a trap for a rollback: an older build reads the table directly, finds the retired value and starts
charging each lot's own price again, with nothing on any screen saying the policy came back. The read-time
translation lives in the new code; the database has to stop carrying the value for the old code to be safe.

So this revision writes `default_price` over every stored `batch_price`. Nothing else in `system_settings` is read or
written. Idempotent: after the first run no row matches, so running it again changes nothing, and a database that
never had the row is left exactly as it was.

Rollback: this one is deliberately one-way. Downgrading does not put `batch_price` back, because putting it back
would restore a policy the owner can no longer see or choose - the very state the issue is about. A shop that wants
a lot's own price to be the price it charges cannot get it from this setting any more.
"""
from alembic import op
import sqlalchemy as sa

revision = "0098_pricing_policy_default_price"
down_revision = "0097_return_item_condition"
branch_labels = None
depends_on = None

RETIRED = "batch_price"
SURVIVING = "default_price"


def upgrade() -> None:
    bind = op.get_bind()
    if "system_settings" not in sa.inspect(bind).get_table_names():
        return
    bind.execute(
        sa.text(
            "UPDATE system_settings SET value = :new WHERE key = 'pricing_policy' AND value = :old"
        ),
        {"new": SURVIVING, "old": RETIRED},
    )


def downgrade() -> None:
    """Nothing to undo: restoring the retired value would hand the old build a policy the screen no longer offers."""
    return
