"""The import's "allow large price changes" is the owner's answer, and it is refused before the first write.

#2353 moves the limit onto the field and makes an approval owner-only: `apply` raises 403 `price_change_needs_owner`
for anyone else. The import form posts that switch as a plain boolean and a pharmacist can send it, so without this
check the refusal arrives halfway down the file, after rows were created and updated, and the run reads as a crash
rather than a decision.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.errors import ApiError  # noqa: E402
from app.modules.catalog.importing.executor import execute  # noqa: E402
from app.modules.catalog.importing.planner import Plan  # noqa: E402


class ImportApprovalIsTheOwnersTests(unittest.TestCase):
    def test_a_pharmacist_cannot_approve_through_the_import(self):
        plan = Plan("catalog")
        plan.approved = True
        with self.assertRaises(ApiError) as ctx:
            execute(None, plan, None, SimpleNamespace(id=7, role="pharmacist"))
        self.assertEqual(getattr(ctx.exception, "status_code", None), 403)
        self.assertEqual(getattr(ctx.exception, "code", None), "price_change_needs_owner")

    def test_the_owner_passes_the_gate(self):
        plan = Plan("catalog")
        plan.approved = True
        try:
            execute(None, plan, None, SimpleNamespace(id=1, role="admin"))
        except ApiError as e:  # pragma: no cover - the gate must not be what stopped it
            self.fail(f"the owner was refused by the import gate: {e}")
        except Exception:
            pass  # past the gate; there is no database in this test, which is the point of the refusal order

    def test_an_unapproved_run_is_not_refused_by_this_gate(self):
        plan = Plan("catalog")  # approved defaults to False
        try:
            execute(None, plan, None, SimpleNamespace(id=7, role="pharmacist"))
        except ApiError as e:  # pragma: no cover
            self.fail(f"an unapproved run was refused as if it were an approval: {e}")
        except Exception:
            pass


if __name__ == "__main__":
    unittest.main()
