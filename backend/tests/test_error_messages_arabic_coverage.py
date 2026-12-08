"""Every error code the backend raises reaches the pharmacist in Arabic, or sits on a list that can only shrink.

The envelope carries a machine `code` next to the English `detail` (app/core/errors.py). The screen shows the
`detail` unless the frontend knows the code, so an untranslated code is read by a pharmacist in English, or, when
the raise carried no sentence at all, as the bare token (`role_forbidden`) - which is not a language either.

Nothing used to stop a new code from being raised untranslated: the code is generated at the raise site and the
catalog (app/core/i18n.py) is a separate file, so the two could drift forever without anyone noticing. This guard
is the stop. It reads every `ApiError(...)` the way the AST gives it - literals kept, an f-string's placeholders
filled with values a real call produces - and asks one question per code: does anything between the raise and the
screen put Arabic in front of the pharmacist?

Covered means one of:
  * the message itself is Arabic (the csv_* and branch_* families build it that way), or
  * app/core/i18n.py translates it (`EXACT` or `PATTERNS`, the same code the HTTP handler runs), or
  * the frontend owns the code: a row in errorMessages.ts / deliveryErrors.ts / inventoryErrors.ts, or one of the
    `code === '...'` branches in api.ts that writes its own Arabic sentence.

KNOWN_MISSING is the measured state when the guard landed: 50 codes, 0 of them Arabic. Most carry an English
sentence, some an f-string; a few carry `str(exc)` - the driver's own words, which is worse than English. The list can only shrink - translating a code fails this test until its line is deleted,
so the list cannot quietly rot, and adding a code that nothing translates fails it too. Paying a line down is the
work; the list is the queue.

This guard watches for the *presence* of a translation. A machine token the frontend matches on is a second
contract: `tests/test_error_i18n.py::test_machine_codes_pass_through` pins that `detail` keeps the token
(`session_closed`, `not_locked`, `attendance_managed_by_sessions`, ...), so translating one in the catalog breaks
the screen instead of fixing it - the row belongs in `frontend/src/shared/api/errorMessages.ts`, and this guard
counts that row as coverage. Translating a token here is the mistake to make once, not twice.
"""
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.i18n import translate_detail  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
FRONTEND_API = REPO / "frontend" / "src" / "shared" / "api"
ARABIC = re.compile(r"[\u0600-\u06FF]")
# values a real call produces, so a message built from an f-string is checked the way a pharmacist meets it
SAMPLES = ("7", "2 boxes", "3 tablets", "L-9", "active", "2026-01-31", "owner")
MAX_VARIANTS = 24

KNOWN_MISSING = frozenset({
    "advance_unsettled_locked_month",
    "backup_invalid",
    "batch_duplicate",
    "batch_not_returnable",
    "batch_recalled",
    "branch_has_party_balance",
    "confirmation_required",
    "count_not_open",
    "csv_duplicate_barcode",
    "csv_negative_values",
    "csv_numeric_invalid",
    "csv_price_too_large",
    "customer_merge_inactive_card",
    "customer_phone_shared",
    "date_invalid",
    "date_range_invalid",
    "eptts_invalid",
    "expense_cash_over_limit",
    "leave_range_too_long",
    "limit_out_of_range",
    "login_throttled",
    "medicine_inactive",
    "muted_invalid",
    "opening_already_recorded",
    "opening_as_of_mismatch",
    "opening_balance_negative",
    "opening_duplicate_party",
    "opening_exceeds_balance",
    "opening_itemised",
    "page_forbidden",
    "payment_exceeds_balance",
    "payment_exceeds_debt",
    "payment_exceeds_po_balance",
    "po_awaiting_approval",
    "po_has_payments",
    "po_item_not_found",
    "po_nothing_received",
    "po_receive_exceeds_remaining",
    "po_status_invalid",
    "po_stock_moved",
    "policy_already_active",
    "role_forbidden",
    "rota_copy_overlap",
    "rota_slot_overlap",
    "settlement_exceeds_balance",
    "settlement_exceeds_outstanding",
    "supplier_has_balance",
    "tax_reason_code_invalid",
    "transfer_not_in_transit",
    "write_off_exceeds_debt",
})


def _literal(node):
    """The literal text of an AST node, or None when the node is a placeholder (a name, a call, a slice)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _constants():
    """Module-level string constants by name, so `detail=PRECONDITION_DETAIL` is read as the sentence it holds."""
    found = {}
    for path in sorted((BACKEND / "app").rglob("*.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                    and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                found.setdefault(node.targets[0].id, set()).add(node.value.value)
    return {name: next(iter(values)) for name, values in found.items() if len(values) == 1}


CONSTANTS = _constants()


def _message_parts(node):
    """A raise's detail as a list of parts: a string for literal text, None for a placeholder."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [_literal(v.value) if isinstance(v, ast.FormattedValue) else _literal(v) for v in node.values]
    if isinstance(node, ast.Name) and node.id in CONSTANTS:
        return [CONSTANTS[node.id]]
    # anything else - `message or "the sentence"`, a helper call, a dict - is read for the literal sentences it can
    # produce. `str(exc)` and a dict produce none, and those stay uncovered: the screen gets driver text or nothing.
    literals = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return literals or None


def _filled(parts):
    """Every combination of the message with its placeholders filled from SAMPLES (capped)."""
    out = [""]
    for part in parts:
        if part is None:
            out = [o + s for o in out for s in SAMPLES][:MAX_VARIANTS]
        else:
            out = [o + part for o in out]
    return out


def _raises():
    """(code, path, line, parts) for every ApiError the app raises; parts is None when the detail is not literal."""
    found = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name != "ApiError":
                continue
            code = next((kw.value.value for kw in node.keywords
                         if kw.arg == "code" and isinstance(kw.value, ast.Constant)
                         and isinstance(kw.value.value, str)), None)
            if code is None and len(node.args) >= 2 and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, int) and isinstance(node.args[1], ast.Constant) \
                    and isinstance(node.args[1].value, str):
                code = node.args[1].value
            if not isinstance(code, str):
                continue
            detail = next((kw.value for kw in node.keywords if kw.arg == "detail"), None)
            if detail is None and len(node.args) >= 3:
                detail = node.args[2]
            # a raiser that builds its own Arabic sentence (a name or a number the dictionary cannot translate)
            has_ar = any(kw.arg == "detail_ar" for kw in node.keywords)
            found.append((code, str(path.relative_to(BACKEND)), node.lineno, _message_parts(detail), has_ar))
    return found


def _frontend_covered():
    """Codes the frontend answers with its own Arabic sentence."""
    covered = set()
    for name in ("errorMessages.ts", "deliveryErrors.ts", "inventoryErrors.ts"):
        path = FRONTEND_API / name
        assert path.exists(), f"{path} is missing: the backend guard reads it to know which codes the screen owns"
        covered |= set(re.findall(r"^\s{2}([a-z0-9_]+)\s*:", path.read_text(encoding="utf-8"), re.M))
    covered |= set(re.findall(r"code === '([a-z0-9_]+)'", (FRONTEND_API / "api.ts").read_text(encoding="utf-8")))
    return covered


def _in_arabic(parts, has_ar=False):
    """True when every reading of this message is Arabic, either written that way, translated by the catalog, or
    built as Arabic at the raiser (`detail_ar`)."""
    if has_ar:
        return True
    if parts is None:
        return False  # a code or a variable we cannot read: not proven Arabic
    return all(ARABIC.search(text) or translate_detail(text) != text for text in _filled(parts))


def _uncovered(sites, covered=None):
    """The codes that reach the screen in neither Arabic nor a frontend sentence. sites: code -> [(path, line, parts)]"""
    covered = _frontend_covered() if covered is None else covered
    return {code for code, raised in sites.items()
            if code not in covered and not all(_in_arabic(parts, has_ar) for _, _, parts, has_ar in raised)}


def _sites(rows):
    sites = {}
    for code, path, line, parts, has_ar in rows:
        sites.setdefault(code, []).append((path, line, parts, has_ar))
    return sites


def test_the_scan_sees_the_raises():
    rows = _raises()
    assert len(rows) > 300, f"only {len(rows)} ApiError raises found: the AST walk stopped seeing the app"
    assert len(_sites(rows)) > 200, "the scan found fewer distinct codes than the app raises"


def test_no_new_code_reaches_the_screen_untranslated():
    missing = _uncovered(_sites(_raises()))
    new = sorted(missing - KNOWN_MISSING)
    assert not new, (
        "these codes are raised and nothing puts Arabic in front of the pharmacist: "
        + ", ".join(new)
        + " - add the sentence to app/core/i18n.py (or a frontend table), or the guard is telling you the code "
          "cannot be shown to a user at all"
    )


def test_the_known_missing_list_only_shrinks():
    paid = sorted(KNOWN_MISSING - _uncovered(_sites(_raises())))
    assert not paid, (
        "these codes are translated now and must be deleted from KNOWN_MISSING, so the list keeps meaning "
        "something: " + ", ".join(paid)
    )


def test_the_guard_catches_a_new_untranslated_code():
    sites = {"brand_new_refusal": [("app/modules/x.py", 1, ["Something new went wrong."], False)]}
    assert _uncovered(sites, covered=set()) == {"brand_new_refusal"}


def test_the_guard_stays_silent_on_a_translated_code():
    sites = {
        "already_arabic": [("app/modules/x.py", 1, ["الصنف مش موجود."], False)],
        "catalog_sentence": [("app/modules/x.py", 2, ["Medicine not found."], False)],
        "frontend_owned": [("app/modules/x.py", 3, ["Some sentence the screen replaces."], False)],
        "built_at_the_raiser": [("app/modules/x.py", 4, ["The restore failed."], True)],
    }
    assert _uncovered(sites, covered={"frontend_owned"}) == set()


# The message the pharmacist reads used to be the text of the server's own exception: a driver error, pg_dump's
# stderr, a library's complaint. That is not a translation gap - it says things the user should not see, and it
# cannot be translated because nobody wrote it. Two codes are exempt because their `str(exc)` is a sentence we wrote
# for the person reading it: `stock_insufficient` (the allocator's "requested 5, available 2") and `backup_invalid`
# (the inspection messages in app/modules/platform/backups.py, translated in the catalog).
LEGACY_EXCEPTION_DETAIL = {"stock_insufficient", "backup_invalid"}


def _exception_text_details():
    """(code, path, line) for every raise whose detail is built from an exception's own text."""
    found = []
    for path in sorted((BACKEND / "app").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            if (getattr(node.func, "id", None) or getattr(node.func, "attr", None)) != "ApiError":
                continue
            code = next((kw.value.value for kw in node.keywords
                         if kw.arg == "code" and isinstance(kw.value, ast.Constant)
                         and isinstance(kw.value.value, str)), None)
            if code is None and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                    and isinstance(node.args[1].value, str):
                code = node.args[1].value
            detail = next((kw.value for kw in node.keywords if kw.arg == "detail"), None)
            if detail is None and len(node.args) >= 3:
                detail = node.args[2]
            if detail is None:
                continue
            for inner in ast.walk(detail):
                if isinstance(inner, ast.Call) and getattr(inner.func, "id", None) == "str" and inner.args \
                        and isinstance(inner.args[0], ast.Name):
                    found.append((code, str(path.relative_to(BACKEND)), node.lineno))
                    break
    return found


def test_no_error_detail_is_built_from_an_exception():
    offenders = sorted({code for code, _, _ in _exception_text_details()} - LEGACY_EXCEPTION_DETAIL)
    assert not offenders, (
        "these refusals send the server's own exception text to the user: " + ", ".join(offenders)
        + " - write the sentence, and log the exception with exc_info"
    )


def test_the_exception_text_list_only_shrinks():
    seen = {code for code, _, _ in _exception_text_details()}
    paid = sorted(LEGACY_EXCEPTION_DETAIL - seen)
    assert not paid, "these no longer send exception text and must leave LEGACY_EXCEPTION_DETAIL: " + ", ".join(paid)
