"""No code a pharmacist can hit reaches them as a sentence they cannot read.

The till's own screens raise refusals from the server, and the cashier reads them. A refusal whose server detail is
English and which the frontend has no Arabic line for is a wall: the cashier cannot tell the customer what is wrong
and cannot fix it.

The rule this test enforces, for every code raised in the routers the till actually calls: an Arabic sentence exists
on at least one side - the frontend's own line for that code, or the server's message itself. A code whose server
detail is already Arabic needs no frontend entry.

The reachable set is DERIVED, never listed: it comes from the router modules below and the service modules they
import, so a new route on those routers extends the set by itself and this guard cannot go stale.
"""
import ast
import pathlib
import re
import unittest

BACKEND = pathlib.Path(__file__).resolve().parent.parent
FRONTEND = BACKEND.parent / "frontend" / "src"

# The routers the point-of-sale screens call. A route added to one of these is inside the guard automatically.
TILL_ROUTERS = [
    "app/modules/pos/api/pos_sales_api.py",
    "app/modules/pos/api/returns.py",
    "app/modules/pos/api/held.py",
    "app/modules/pos/api/shifts.py",
    "app/modules/pos/api/daily_closing.py",
    "app/modules/pos/api/insurance_api.py",
    "app/modules/pos/api/delivery.py",
    "app/modules/catalog/api/medicines_api.py",
]

# Codes the app answers by HTTP status before any screen sees the body: the session and permission layer shows its
# own message (sign in again, you are not allowed here) whatever the code says. They are reachable, but a per-code
# Arabic line would never be the thing the cashier reads.
STATUS_LEVEL = {
    "authentication_required", "token_invalid", "session_expired", "session_closed", "user_inactive",
    "login_throttled", "permission_required", "role_forbidden", "page_forbidden", "branch_forbidden",
    "report_owner_only", "credit_limit_owner_only",
}

ARABIC = re.compile(r"[\u0600-\u06FF]")
RAISE = re.compile(r'ApiError\(\s*(\d{3})\s*,\s*"([a-z0-9_]+)"\s*,\s*[f]?("""|\'|")(.*?)(?:"""|\'|")\s*[,)]', re.S)


def _imported_modules(path: pathlib.Path) -> set[pathlib.Path]:
    text = path.read_text()
    names = re.findall(r"^from (app\.[\w.]+) import", text, re.M) + re.findall(r"^import (app\.[\w.]+)", text, re.M)
    out = set()
    for name in names:
        candidate = BACKEND / (name.replace(".", "/") + ".py")
        if candidate.exists():
            out.add(candidate)
    return out


def reachable_raises() -> dict[str, list[tuple[int, str]]]:
    """code -> [(status, message)] for every refusal raised in the till's routers and the app modules behind them.

    Follows the imports out from each router a few levels deep (a router calls a service, the service calls the
    shared refusal rules), so a refusal added behind the till is inside the guard without anyone editing a list.
    """
    modules = set()
    frontier = {BACKEND / router for router in TILL_ROUTERS}
    for _depth in range(4):
        modules |= frontier
        frontier = {m for path in frontier for m in _imported_modules(path)} - modules
    found: dict[str, list[tuple[int, str]]] = {}
    for path in modules:
        for status, code, _quote, message in RAISE.findall(path.read_text()):
            found.setdefault(code, []).append((int(status), message))
    return found


def frontend_codes() -> set[str]:
    """Codes the frontend has its own Arabic line for: a `code === '...'` branch, or a key in one of the error maps
    (errorMessages.ts and the per-area *Errors.ts tables next to it, which hold the same kind of line)."""
    codes = set(re.findall(r"code === '([a-z0-9_]+)'", "\n".join(p.read_text() for p in FRONTEND.rglob("*.ts*"))))
    for path in FRONTEND.rglob("*.ts"):
        if re.search(r"(errorMessages|Errors)\.ts$", path.name, re.I):
            codes |= set(re.findall(r"^  ([a-z0-9_]+): \{", path.read_text(), re.M))
    return codes


class ErrorMessagesArabicTests(unittest.TestCase):
    def test_every_reachable_refusal_can_be_read_in_arabic(self):
        raised = reachable_raises()
        self.assertGreater(len(raised), 20, "the derivation found almost nothing - the router list is wrong")
        mapped = frontend_codes()
        offenders = []
        for code, messages in raised.items():
            if code in STATUS_LEVEL or code in mapped:
                continue
            if all(ARABIC.search(message) for _status, message in messages):
                continue  # the server's own sentence is Arabic
            offenders.append(code)
        self.assertEqual(
            offenders,
            [],
            "These refusals reach the cashier in English with no Arabic line anywhere:\n  "
            + "\n  ".join(sorted(offenders)),
        )

    def test_the_guard_sees_the_routers_it_claims_to(self):
        """A guard that silently stops seeing the till's refusals is worse than none."""
        raised = reachable_raises()
        for code in ("shift_required", "price_changed", "discount_needs_admin", "stock_insufficient"):
            self.assertIn(code, raised, f"{code} should be reachable from the till's routers")


GENERIC_RESTATEMENT = re.compile(
    r"^(?:ال)?\S+(?: (?:ال)?\S+)? (?:مش|غير) (?:صالحة|صالح|مكتملة|مكتمل|مسموحة|مسموح)\.?$"
)


def frontend_sentences() -> dict[str, str]:
    """code -> the Arabic line the frontend holds for it (a row of errorMessages.ts or a per-area *Errors.ts)."""
    out: dict[str, str] = {}
    for path in FRONTEND.rglob("*.ts"):
        if re.search(r"(errorMessages|Errors)\.ts$", path.name, re.I):
            for code, ar in re.findall(r"^  ([a-z0-9_]+): \{ ar: '([^']*)'", path.read_text(), re.M):
                out.setdefault(code, ar)
    return out


def server_catalog() -> dict[str, str]:
    """The server's catalog, read from source so this test keeps needing no app import."""
    tree = ast.parse((BACKEND / "app" / "core" / "i18n.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", None) == "EXACT")
    return ast.literal_eval(node.value)


def cashier_sentences() -> dict[str, str]:
    """code -> the Arabic sentence a cashier actually reads for it.

    The frontend's own line wins when it has one, because api.ts replaces the server's detail with it; otherwise the
    server's catalog entry for the sentence the router raises. A code with no Arabic on either side is left out -
    test_every_reachable_refusal_can_be_read_in_arabic owns that gap.
    """
    table = frontend_sentences()
    catalog = server_catalog()
    out: dict[str, str] = {}
    for code, messages in reachable_raises().items():
        if code in table:
            out[code] = table[code]
            continue
        for _status, message in messages:
            if message in catalog:
                out[code] = catalog[message]
                break
    return out


class ErrorSentenceTests(unittest.TestCase):
    """#1551: the sentence has to name the cause. A guard that only asks whether a sentence exists passes a line
    that tells a cashier their quantity is wrong when the quantity was fine and the unit was the problem."""

    def test_no_two_codes_share_one_arabic_sentence(self):
        seen: dict[str, str] = {}
        offenders = []
        for code, sentence in sorted(cashier_sentences().items()):
            if code in STATUS_LEVEL:
                continue
            if sentence in seen:
                offenders.append(f"{seen[sentence]} and {code} both read: {sentence}")
            seen.setdefault(sentence, code)
        self.assertEqual(offenders, [], "two refusals say the same thing, so neither names its cause:\n  "
                         + "\n  ".join(offenders))

    def test_every_arabic_line_names_the_cause_not_the_code(self):
        offenders = [
            f"{code}: {sentence}"
            for code, sentence in sorted(cashier_sentences().items())
            if code not in STATUS_LEVEL and GENERIC_RESTATEMENT.match(sentence)
        ]
        self.assertEqual(offenders, [], "these sentences only restate their own code, so a cashier cannot act on "
                         "them - give the refusal a sentence that names the cause, or a clearer code:\n  "
                         + "\n  ".join(offenders))


if __name__ == "__main__":
    unittest.main()
