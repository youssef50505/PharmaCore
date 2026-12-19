"""Regenerate backend/tests/fixtures/pos_golden.json from the real API.

The fixture is the server's own answer for each basket in scripts/pos_golden.py, so it is written by
asking the server, never by computing the numbers here. Run it after any change to sale money maths
or to the till's computeTotals, and commit the diff with the change.
"""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# A throwaway database: the generator never touches backend/data or a live shop.
TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posgolden_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'golden.db').as_posix()}"
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")

from scripts.pos_golden import FIXTURE_PATH, build_fixture, dump_fixture  # noqa: E402


def main() -> int:
    text = dump_fixture(build_fixture())
    FIXTURE_PATH.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_PATH.write_text(text, encoding="utf-8")
    print(f"wrote {FIXTURE_PATH} ({text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
