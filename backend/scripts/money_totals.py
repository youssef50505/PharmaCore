"""Print exact totals of every money column (SUM and row count) as JSON. Run before and after the
money migration on a copy and diff the two outputs. Uses DATABASE_URL like the app. Read-only."""
import json
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sqlalchemy import inspect, text  # noqa: E402

from app.core.database import engine  # noqa: E402
import importlib.util  # noqa: E402

COLUMNS = []
for fname in ("0011_money_numeric.py", "0012_money_numeric_rest.py"):
    spec = importlib.util.spec_from_file_location("m", Path(__file__).resolve().parent.parent / "migrations/versions" / fname)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    COLUMNS += mod.COLUMNS

out = {}
insp = inspect(engine)
tables = set(insp.get_table_names())
with engine.connect() as c:
    for t, col, _s in COLUMNS:
        if t not in tables or col not in {x["name"] for x in insp.get_columns(t)}:
            continue
        n, s = c.execute(text(f'SELECT count("{col}"), coalesce(sum("{col}"), 0) FROM "{t}"')).one()
        out[f"{t}.{col}"] = {"rows": int(n), "sum": str(round(Decimal(str(s)), _s))}
print(json.dumps(out, indent=1, sort_keys=True))
