"""The scrubbing half of app.core.monitoring, pinned before it moves.

`scrub_event` decides what leaves the machine: an allow-list rebuild of the event, paths cut down to the app package,
messages and route numbers reduced to a marker. These tests pin the branches the suite did not reach: a page frame
that is a URL, a bare filename with no folder, a message that must never be sent, and the dropped breadcrumbs.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.monitoring import (  # noqa: E402
    REDACTED,
    _drop_breadcrumb,
    _safe_filename,
    _scrub_exception,
    _scrub_frame,
    scrub_event,
)


class SafeFilenameTests(unittest.TestCase):
    def test_a_page_frame_keeps_the_file_and_drops_the_origin(self):
        self.assertEqual(
            _safe_filename("https://user:secret@shop.example.com:8443/static/js/app.js"),
            "static/js/app.js",
        )

    def test_an_install_path_keeps_only_the_part_inside_the_app_package(self):
        self.assertEqual(_safe_filename("/home/mona/pharmacore/backend/app/modules/pos/sales.py"),
                         "app/modules/pos/sales.py")
        self.assertEqual(_safe_filename("C:\\Users\\mona\\pharmacore\\app\\main.py"), "app/main.py")

    def test_a_bare_filename_is_kept_as_is(self):
        self.assertEqual(_safe_filename("bundle.js"), "bundle.js")

    def test_nothing_becomes_an_empty_string(self):
        self.assertEqual(_safe_filename(None), "")


class ScrubEventTests(unittest.TestCase):
    def test_a_message_is_redacted_because_it_can_carry_a_name_or_an_amount(self):
        out = scrub_event({"message": "Ahmed Ali paid 250.00 at the till"})
        self.assertEqual(out["message"], REDACTED)
        self.assertNotIn("Ahmed", str(out))

    def test_a_transaction_keeps_the_route_and_loses_the_record_number(self):
        out = scrub_event({"transaction": "/api/customers/1842/account"})
        self.assertEqual(out["transaction"], "/api/customers/N/account")

    def test_the_page_route_is_kept_without_numbers(self):
        out = scrub_event({"contexts": {"page": {"route": "/invoices/9917"}}})
        self.assertEqual(out["contexts"]["page"]["route"], "/invoices/N")

    def test_only_the_named_contexts_survive(self):
        out = scrub_event({"contexts": {"runtime": {"name": "node", "version": "20", "extra": "x"},
                                        "device": {"model": "secret phone"}}})
        self.assertEqual(out["contexts"], {"runtime": {"name": "node", "version": "20"}})

    def test_the_server_name_is_fixed_and_the_event_id_survives(self):
        out = scrub_event({"event_id": "abc123", "server_name": "mona-laptop"})
        self.assertEqual(out["server_name"], "pharmacore")
        self.assertEqual(out["event_id"], "abc123")

    def test_an_exception_value_is_never_sent(self):
        out = scrub_event({"exception": {"values": [{
            "type": "ValueError", "value": "customer 01055550101 not found", "module": "app.modules.pos",
            "stacktrace": {"frames": [{"filename": "/home/mona/app/modules/pos/x.py", "function": "f", "lineno": 3}]},
            "mechanism": {"type": "generic", "handled": True},
        }]}})
        value = out["exception"]["values"][0]
        self.assertEqual(value["value"], REDACTED)
        self.assertEqual(value["stacktrace"]["frames"][0]["filename"], "app/modules/pos/x.py")
        self.assertEqual(value["mechanism"], {"type": "generic", "handled": True})


class FrameAndBreadcrumbTests(unittest.TestCase):
    def test_a_frame_drops_empty_fields_but_keeps_the_in_app_flag(self):
        # `in_app` is a bool, and the filter drops only None and "": False survives on purpose
        self.assertEqual(_scrub_frame({"function": "f"}), {"function": "f", "in_app": False})
        self.assertEqual(_scrub_frame({}), {"in_app": False})

    def test_an_exception_without_a_type_is_named_exception(self):
        self.assertEqual(_scrub_exception({})["type"], "Exception")

    def test_breadcrumbs_are_dropped(self):
        self.assertIsNone(_drop_breadcrumb({"message": "clicked"}))
        self.assertIsNone(_drop_breadcrumb(None, {"hint": 1}))


if __name__ == "__main__":
    unittest.main()
