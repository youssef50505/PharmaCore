"""Inventory, stock count, shortage and catalog-import refusals come back in Arabic when the caller asks for Arabic.

Each English text below is the exact string the service raises. A new refusal that is not translated falls back to
English on an Arabic screen, so the AST scan at the end keeps the catalog in step with the code.
"""
import ast
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.i18n import translate_detail  # noqa: E402

ARABIC = re.compile("[\u0600-\u06ff]")
APP = Path(__file__).resolve().parent.parent / "app"

CASES = {
    "Matching batch not found in this branch.": None,
    "This batch does not belong to that medicine and branch.": None,
    "Unsupported movement_type.": None,
    "Enter a count for at least one batch.": None,
    "The same batch appears twice in the count with different quantities.": None,
    "You can only count stock in your own branch.": None,
    "A disposed or returned batch cannot get stock back through a stocktake.": None,
    "Batch already has zero stock.": None,
    "Batch stock changed while handling it; refresh and retry.": None,
    "Stocktake not found.": None,
    "Choose the branch to count.": None,
    "Stock count not found.": None,
    "This branch has no batch of this medicine to count.": None,
    "This batch is not in the count.": None,
    "Scan at least one item before applying the count.": None,
    "Choose a branch.": None,
    "Item name is required.": None,
    "Shortage request not found.": None,
    "Invalid shortage status filter.": None,
    "Invalid shortage status.": None,
    "Unknown import kind. Use catalog, price-list, or eda-catalog.": None,
    "Import run not found.": None,
    "User is not assigned to a branch.": None,
    "Cannot deduct 12; batch only has 5.": ("12", "5"),
    "Batch #41 not found.": ("41",),
    "This count differs by 1520.50 (over the owner's limit). Send it as a stock count for the owner to approve.": ("1520.50",),
    "This write-off is worth 3000.00 at cost, over the owner's limit (500 EGP or 10%). Record it as a stock count for the owner to approve.": ("3000.00", "500", "10"),
    "This gain is worth 3000.00 at cost, over the owner's limit (500 EGP or 10%). Record it as a stock count for the owner to approve.": ("3000.00", "500", "10"),
    "Stock count #7 is awaiting_approval.": ("7", "مستني الموافقة"),
    "Stock count #7 is applied.": ("7", "اتطبق"),
    "Stock count #7 is cancelled.": ("7", "ملغي"),
    "Stock count #7 is no longer waiting to be applied.": ("7",),
    "Stock count #7 is not waiting for approval.": ("7",),
    "The file is larger than 7 MB.": ("7",),
    "Barcode in CSV row 15 has spaces or non-ASCII characters.": ("15",),
    "Value out of range in CSV row 15 (stock above 100000000, barcode over 80 or name over 160 characters).": ("15", "100000000"),
}


class InventoryErrorsAr(unittest.TestCase):
    def test_every_text_is_arabic_and_keeps_its_numbers(self):
        for en, must_have in CASES.items():
            ar = translate_detail(en)
            self.assertNotEqual(ar, en, en)
            self.assertTrue(ARABIC.search(ar), ar)
            self.assertFalse(re.search("[A-Za-z]{3,}", ar), f"English left in: {ar}")
            for piece in must_have or ():
                self.assertIn(piece, ar, en)

    def test_english_stays_untouched_when_nothing_matches(self):
        self.assertEqual(translate_detail("Some message nobody translated."), "Some message nobody translated.")

    def test_every_inventory_and_import_refusal_in_code_has_an_arabic_text(self):
        """Walk the services: each plain or f-string English detail must translate (Arabic-only details are fine)."""
        missing = []
        for pattern in ("modules/inventory/**/*.py", "modules/catalog/api/*.py"):
            for path in sorted(APP.glob(pattern)):
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if not isinstance(node, ast.Call):
                        continue
                    name = getattr(node.func, "id", "")
                    msg = None
                    if name == "ApiError" and len(node.args) >= 3:
                        msg = node.args[2]
                    elif name == "HTTPException":
                        msg = next((k.value for k in node.keywords if k.arg == "detail"), None)
                    if isinstance(msg, ast.Constant) and isinstance(msg.value, str):
                        text = msg.value
                    elif isinstance(msg, ast.JoinedStr):
                        text = "".join(v.value if isinstance(v, ast.Constant) else "7" for v in msg.values)
                    else:
                        continue
                    if ARABIC.search(text):
                        continue  # already written in Arabic
                    if translate_detail(text) == text:
                        missing.append(f"{path.name}:{node.lineno}: {text}")
        self.assertEqual(missing, [], "English refusals with no Arabic text:\n" + "\n".join(missing))


if __name__ == "__main__":
    unittest.main()
