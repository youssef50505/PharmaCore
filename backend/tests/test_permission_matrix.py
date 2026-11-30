"""Permission matrix: pins exactly which pages and capabilities each of the 4 roles gets.

New ERP pages (purchasing, ledger, payroll, warehouses, ...) must be granted deliberately:
adding one to ROLE_PAGES changes this snapshot and the diff shows who gains access.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.permissions import ALL_PAGES, OWNER_ROLES, ROLE_PAGES, ROLES, permissions_for  # noqa: E402

EXPECTED = {
    "admin": {
        "pages": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers", "finance",
                  "employees", "shifts", "hours", "advances", "rota", "reports", "notifications", "barcodes",
                  "branches", "security", "settings", "digest", "ledger", "payroll", "controlled", "transfers", "stockledger", "recalls", "delivery", "insurance"],
        "see_profit": True, "close_shift": True, "manage_drawer": True, "see_expected_cash": True,
        "manage_staff": True, "view_staff": True, "purchases": True, "finance": True,
    },
    "pharmacist": {
        "pages": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers",
                  "employees", "shifts", "hours", "reports", "notifications", "barcodes", "controlled", "transfers", "stockledger", "recalls", "delivery"],
        "see_profit": False, "close_shift": True, "manage_drawer": True, "see_expected_cash": False,
        "manage_staff": False, "view_staff": True, "purchases": True, "finance": False,
    },
    "assistant": {
        "pages": ["dashboard", "pos", "medicines", "customers", "shifts", "hours", "notifications", "barcodes", "delivery"],
        "see_profit": False, "close_shift": True, "manage_drawer": False, "see_expected_cash": False,
        "manage_staff": False, "view_staff": False, "purchases": False, "finance": False,
    },
    "delivery": {
        "pages": ["dashboard", "hours", "delivery"],
        "see_profit": False, "close_shift": False, "manage_drawer": False, "see_expected_cash": False,
        "manage_staff": False, "view_staff": False, "purchases": False, "finance": False,
    },
}

CAPS = ("see_profit", "close_shift", "manage_drawer", "see_expected_cash", "manage_staff", "view_staff", "purchases", "finance")


class PermissionMatrixTests(unittest.TestCase):
    def test_every_role_matches_the_pinned_matrix(self):
        self.assertEqual(sorted(EXPECTED), sorted(ROLE_PAGES), "a role was added or renamed; pin its matrix here")
        for role, want in EXPECTED.items():
            with self.subTest(role=role):
                got = permissions_for(role, {})
                self.assertEqual(got["pages"], want["pages"])
                for cap in CAPS:
                    self.assertEqual(got[cap], want[cap], f"{role}.{cap}")

    def test_no_orphan_pages_and_roles_are_valid(self):
        # Every page some role has is reachable through the matrix, and every listed role is a real role.
        for role in ROLE_PAGES:
            self.assertIn(role, ROLES)
        granted = {p for pages in ROLE_PAGES.values() for p in pages}
        self.assertEqual(granted | {"hours"}, set(ALL_PAGES))

    def test_owner_role_aliases_match_admin(self):
        # Roles are being renamed admin -> owner: both names in OWNER_ROLES must give the same
        # capabilities, and the is_owner helper (used by the branch-scope and pay gates) must accept both.
        from app.core.permissions import is_owner, can_see_profit
        self.assertEqual(sorted(OWNER_ROLES), ["admin", "owner"])
        for role in OWNER_ROLES:
            with self.subTest(role=role):
                self.assertTrue(is_owner(role))
                self.assertTrue(can_see_profit(role))
                self.assertEqual(permissions_for(role, {}), permissions_for("admin", {}))
        self.assertFalse(is_owner("pharmacist"))

    def test_unknown_role_gets_hours_only(self):
        got = permissions_for("no-such-role", {})
        self.assertEqual(got["pages"], ["hours"])
        self.assertFalse(got["finance"])


if __name__ == "__main__":
    unittest.main()
