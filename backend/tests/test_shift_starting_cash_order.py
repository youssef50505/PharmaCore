"""The next opener's float comes from the last count of the drawer, whatever the engine thinks of a NULL.

`last_closed_shift` ordered by `closed_at DESC, id DESC` over a column that is nullable. PostgreSQL sorts NULLs
first on DESC and SQLite sorts them last, so a row that says `closed` with no `closed_at` would be "the last count"
on one engine and not on the other, and the figure it feeds is the starting cash of the next shift (#1570). No
write path in the app produces such a row - closing sets the timestamp and the status together - so this is a
latent difference for a restored dump or a future path that forgets one of the two writes.

The behavioural half cannot fail on SQLite, because SQLite happens to sort NULLs last already; the assertion on the
statement is what pins the engine-independent construct."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_floatorder_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'floatorder.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Register, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_lifecycle import last_closed_out, last_closed_shift  # noqa: E402


class StartingCashOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch = 1
            register = Register(branch_id=cls.branch, name="Drawer A", is_active=True)
            db.add(register)
            db.commit()
            cls.register = register.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def open_and_close(self, counted):
        r = self.c.post("/api/shifts/open", json={"branch_id": self.branch, "register_id": self.register,
                                                  "opening_cash": 0}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        r = self.c.post(f"/api/shifts/{shift_id}/close",
                        json={"counted_cash": counted, "difference_reason": "counted at close"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    def test_a_closed_row_with_no_close_time_never_outranks_a_counted_one(self):
        first = self.open_and_close(120.00)
        second = self.open_and_close(45.00)
        with SessionLocal() as db:
            # the row a restored dump or a future close path could leave behind: closed, counted, no timestamp
            db.query(Shift).filter(Shift.id == second).update({Shift.closed_at: None})
            db.commit()
            picked = last_closed_shift(db, self.register)
            self.assertIsNotNone(picked)
            self.assertEqual(picked.id, first)  # the drawer's real last count, not the row with no close time
            self.assertEqual(Decimal(str(picked.counted_cash)), Decimal("120.00"))
            notice = last_closed_out(db, self.register)
            self.assertEqual(Decimal(str(notice["counted_cash"])), Decimal("120.00"))

    def test_the_statement_does_not_leave_a_null_close_to_the_engine(self):
        """The construct, not the outcome: `NULLS LAST` is what makes the pick the same on both engines.

        This is the half that fails on main: SQLite sorts NULLs last already, so the behavioural case above passes
        there either way, and PostgreSQL is where the two engines would disagree."""
        seen: list[str] = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            if "FROM shifts" in statement:
                seen.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            with SessionLocal() as db:
                last_closed_shift(db, self.register)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        self.assertTrue(seen, "no statement read the shifts table")
        self.assertIn("NULLS LAST", seen[0].upper(), seen[0])


if __name__ == "__main__":
    unittest.main()
