"""When a medicine became a controlled drug.

The controlled-drug register lists every stock movement of a medicine whose `controlled_class` is set. Flagging a
medicine that had already been selling therefore pulled its whole history into the register: sales made when it was
an ordinary medicine appeared as controlled dispensing, each flagged "missing prescription" on the register and in
its export. `controlled_since` records the moment of the flag, and the register starts there. NULL means "for as long
as its history goes", which is right for a medicine created already controlled and is what every existing row keeps.
Rollback: `alembic downgrade 0064_recall_loose_units` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0065_controlled_since"
down_revision = "0064_recall_loose_units"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "medicines" not in set(sa.inspect(bind).get_table_names()):
        return
    if "controlled_since" in _columns(bind, "medicines"):
        return
    op.add_column("medicines", sa.Column("controlled_since", sa.DateTime, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "medicines" in set(sa.inspect(bind).get_table_names()) and "controlled_since" in _columns(bind, "medicines"):
        op.drop_column("medicines", "controlled_since")
