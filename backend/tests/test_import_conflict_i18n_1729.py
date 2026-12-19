"""The import report says what disagrees in the screen's language, not in English with the spreadsheet's keys (#1729).

The preview is the only place the pharmacist learns why a medicine did not arrive. The status and the field name were
already Arabic, but the sentence that says what disagrees was English, built in the backend with the raw column keys:
"Rows 2, 3 are the same product but disagree (name_en: 'Panadol Extra' vs 'Panadol Extra (second line)'; ...)".
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.catalog.importing.dedupe import merge_rows  # noqa: E402
from app.modules.catalog.importing.planner import plan_catalog  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402
from tests.test_catalog_import_core import clean  # noqa: E402

OPT = ImportOptions()


def two_rows_that_disagree():
    barcode = "6221001000101"
    return [
        clean(2, barcode=barcode, name_en="Panadol Extra", purchase_price="15.76"),
        clean(3, barcode=barcode, name_en="Panadol Extra (second line)", purchase_price="20.00"),
    ]


def test_the_conflict_is_carried_as_fields_and_values():
    rows = two_rows_that_disagree()
    cand = merge_rows(rows)[0]
    assert cand.conflict  # the English sentence is still there for anything that reads it
    assert {"field": "name_en", "values": ["Panadol Extra", "Panadol Extra (second line)"]} in cand.conflict_fields
    assert {"field": "purchase_price", "values": ["15.76", "20.00"]} in cand.conflict_fields


def test_the_preview_payload_carries_that_structure():
    plan = plan_catalog(two_rows_that_disagree(), [], OPT)
    item = next(i for i in plan.items if i.action == "conflict")
    payload = item.as_dict()
    assert payload["conflict_fields"] == [
        {"field": "name_en", "values": ["Panadol Extra", "Panadol Extra (second line)"]},
        {"field": "purchase_price", "values": ["15.76", "20.00"]},
    ]
    assert "name_en" in payload["reason"]  # unchanged for the English reader


def test_a_bad_price_issue_names_the_value_that_was_wrong():
    row = clean(4, barcode="6221001000102", name_en="Panadol", purchase_price="abc")
    issue = next(i for i in row.issues if i.code == "bad_number")
    assert issue.field == "purchase_price"
    assert issue.as_dict()["value"] == "abc"
