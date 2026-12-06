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
RAISE_CALL = re.compile(r'ApiError\(\s*(\d{3})\s*,\s*"([a-z0-9_]+)"\s*,', re.S)


def _call_text(text: str, start: int) -> str:
    """The whole ApiError(...) call, from its opening parenthesis to the matching close.

    Read this way rather than with a pattern for the detail string because a sentence is often several adjacent
    f-strings on separate lines: a pattern that stops at the first quote sees a fragment, and a fragment without the
    Arabic in it makes an Arabic refusal look English."""
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return text[start:]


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
        text = path.read_text()
        for m in RAISE_CALL.finditer(text):
            call = _call_text(text, text.index("(", m.start()))
            # a sentence built by a helper lives in the helper, so the helper's body is read with the call: without
            # it an Arabic refusal built in a function looks English here
            helper = re.search(r",\s*([A-Za-z_]\w*)\s*\(", call)
            if helper:
                call += "\n" + _helper_body(text, helper.group(1))
            found.setdefault(m.group(2), []).append((int(m.group(1)), call))
    return found


def _helper_body(module_text: str, helper: str) -> str:
    """The body of the function that builds a refusal's sentence, or '' when it is not defined in that module."""
    found = re.search(rf"^def {re.escape(helper)}\(.*?(?=^def |\Z)", module_text, re.S | re.M)
    return found.group(0) if found else ""


def _helper_body(module_text: str, helper: str) -> str:
    """The body of the function that builds a refusal's sentence, or '' when it is not defined in that module."""
    start = re.search(rf"^def {re.escape(helper)}\(.*?(?=^def |\Z)", module_text, re.S | re.M)
    return start.group(0) if start else ""


def frontend_codes() -> set[str]:
    """Codes the frontend has its own Arabic line for: a `code === '...'` branch, or a key in one of the error maps
    (errorMessages.ts and the per-area *Errors.ts tables next to it, which hold the same kind of line)."""
    codes = set(re.findall(r"code === '([a-z0-9_]+)'", "\n".join(p.read_text() for p in FRONTEND.rglob("*.ts*"))))
    for path in FRONTEND.rglob("*.ts"):
        if re.search(r"(errorMessages|Errors)\.ts$", path.name, re.I):
            codes |= set(re.findall(r"^  ([a-z0-9_]+): \{", path.read_text(), re.M))
    return codes


# How many reachable refusals are still English on the server and therefore read from a line the till owns. A ceiling,
# not a target: every sentence made Arabic on the server lowers the measured number, and a new English-only refusal
# raises it and fails here. Lower this when the measured count drops - never raise it without a reason in the diff.
ENGLISH_ONLY_CEILING = 98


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

    def test_the_count_of_refusals_the_till_still_covers_is_kept(self):
        """The number from #1641, kept by CI instead of measured once by hand.

        A refusal the server writes in English is read from the till's own line, so the sentence that knew the
        medicine, the batch or the amount is lost. That count can only fall as sentences become Arabic; it is printed
        on every run so the next person reads the current number rather than the one in the issue."""
        raised = reachable_raises()
        mapped = frontend_codes()
        english_only = sorted(
            code for code, messages in raised.items()
            if code not in STATUS_LEVEL and code in mapped
            and not all(ARABIC.search(message) for _status, message in messages)
        )
        print(f"\n{len(english_only)} of {len(raised)} reachable refusals are English on the server and read from a "
              f"till line: {', '.join(english_only)}")
        self.assertLessEqual(
            len(english_only),
            ENGLISH_ONLY_CEILING,
            "More refusals are English on the server than the ceiling allows. Either the sentence moved out of Arabic "
            "or a new English refusal arrived; both are a regression, not a number to raise:\n  "
            + "\n  ".join(english_only),
        )

    def test_the_guard_sees_the_routers_it_claims_to(self):
        """A guard that silently stops seeing the till's refusals is worse than none."""
        raised = reachable_raises()
        for code in ("shift_required", "price_changed", "discount_needs_admin", "stock_insufficient"):
            self.assertIn(code, raised, f"{code} should be reachable from the till's routers")


if __name__ == "__main__":
    unittest.main()
