"""Optional Sentry reporting: off by default, and nothing that identifies a patient or a sale can leave the PC.

The first tests are the failing-first contract for the scrubber; the last two run a real application in a fresh process
with a capturing transport, so they exercise the real SDK pipeline (integrations, before_send, data collection)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.monitoring import REDACTED, scrub_event  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
SECRETS = ["Mona Hassan", "01012345678", "Bearer abc.def.ghi", "198.51.100.7", "C:/Users/mona/pharmacy", "panadol-extra", "SESSION=zzz"]


def rich_event() -> dict:
    return {
        "event_id": "e1", "timestamp": "2026-12-04T10:00:00Z", "platform": "python", "level": "error",
        "release": "2.0.6", "environment": "production", "server_name": "MONA-PHARMACY-PC", "sdk": {"name": "sentry.python", "version": "3.0.2"},
        "request": {"url": "http://x/api/customers/55", "data": {"name": "Mona Hassan", "phone": "01012345678"},
                    "headers": {"Authorization": "Bearer abc.def.ghi", "X-Forwarded-For": "198.51.100.7"}, "cookies": {"a": "SESSION=zzz"}, "query_string": "q=Mona Hassan"},
        "user": {"id": 7, "username": "mona", "ip_address": "198.51.100.7"},
        "extra": {"customer": "Mona Hassan"}, "tags": {"customer": "Mona Hassan"},
        "breadcrumbs": {"values": [{"message": "SELECT * FROM customers WHERE phone='01012345678'"}]},
        "logentry": {"message": "could not save sale for Mona Hassan", "params": ["Mona Hassan"]},
        "transaction": "/api/customers/55/debt",
        "contexts": {"runtime": {"name": "CPython", "version": "3.13.1", "build": "x"}, "os": {"name": "Windows", "version": "11", "kernel_version": "10.0"}, "device": {"name": "MONA-PC"}},
        "exception": {"values": [{
            "type": "ValueError", "value": "bad phone 01012345678 for Mona Hassan", "module": "builtins",
            "mechanism": {"type": "asgi", "handled": False},
            "stacktrace": {"frames": [{
                "filename": "C:/Users/mona/pharmacy/engine/app/modules/customers/service.py", "abs_path": "C:/Users/mona/pharmacy/engine/app/modules/customers/service.py",
                "function": "save", "lineno": 42, "in_app": True, "vars": {"customer": "Mona Hassan", "item": "panadol-extra"},
                "context_line": "name = 'Mona Hassan'", "pre_context": ["x"], "post_context": ["y"]}]}}]},
    }


class Scrubber(unittest.TestCase):
    def test_nothing_identifying_survives(self):
        out = json.dumps(scrub_event(rich_event()), ensure_ascii=False)
        for secret in SECRETS + ["MONA", "mona", "Mona"]:
            self.assertNotIn(secret, out, secret)

    def test_what_a_developer_needs_survives(self):
        out = scrub_event(rich_event())
        exc = out["exception"]["values"][0]
        self.assertEqual(exc["type"], "ValueError")
        self.assertEqual(exc["value"], REDACTED)
        frame = exc["stacktrace"]["frames"][0]
        self.assertEqual((frame["filename"], frame["function"], frame["lineno"]), ("app/modules/customers/service.py", "save", 42))
        self.assertEqual(out["release"], "2.0.6")
        self.assertEqual(out["transaction"], "/api/customers/N/debt")
        self.assertEqual(out["contexts"]["runtime"], {"name": "CPython", "version": "3.13.1"})
        self.assertEqual(out["message"], REDACTED)

    def test_unknown_keys_are_dropped_not_passed_through(self):
        ev = rich_event()
        ev["some_future_field"] = "Mona Hassan"
        self.assertNotIn("some_future_field", scrub_event(ev))


def run_py(code: str, **env) -> subprocess.CompletedProcess:
    import os
    full = dict(os.environ, PHARMACORE_DEMO_DATA="0", PHARMACORE_SENTRY_DSN="")
    full.update(env)
    return subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=full, capture_output=True, text=True, timeout=180)


APP_PRELUDE = "import os,tempfile;d=tempfile.mkdtemp();os.environ['DATABASE_URL']='sqlite:///'+d+'/t.db'\n"


class OffByDefault(unittest.TestCase):
    def test_without_a_dsn_the_sdk_is_never_loaded(self):
        p = run_py(APP_PRELUDE + "import sys;from app.main import app;from app.core import monitoring;print('SDK',('sentry_sdk' in sys.modules),'ON',monitoring.is_enabled())")
        self.assertIn("SDK False ON False", p.stdout, p.stdout + p.stderr[-600:])


class EndToEnd(unittest.TestCase):
    def test_a_real_server_error_reaches_the_transport_scrubbed(self):
        code = APP_PRELUDE + r'''
import json
from sentry_sdk.transport import Transport
sent = []
class Capture(Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            ev = item.get_event()
            if ev is not None:
                sent.append(ev)
from app.core import monitoring
import app.main as m
assert monitoring.init_monitoring(m.app.version, transport=Capture(), dsn="https://publickey@127.0.0.1:9/1")
from fastapi import APIRouter
r = APIRouter()
@r.post("/api/_boom/{n}")
def boom(n: int):
    raise ValueError("bad phone 01012345678 for Mona Hassan")
m.app.include_router(r)
from fastapi.testclient import TestClient
c = TestClient(m.app, raise_server_exceptions=False)
resp = c.post("/api/_boom/55?q=Mona%20Hassan", json={"name": "Mona Hassan", "phone": "01012345678"},
              headers={"Authorization": "Bearer abc.def.ghi", "X-Forwarded-For": "198.51.100.7", "Cookie": "SESSION=zzz"})
import sentry_sdk
sentry_sdk.flush(timeout=5)
print("STATUS", resp.status_code, "EVENTS", len(sent))
blob = json.dumps(sent, ensure_ascii=False)
for s in ["Mona", "01012345678", "abc.def.ghi", "198.51.100.7", "SESSION=zzz", "publickey"]:
    assert s not in blob, ("LEAK", s, blob[:1500])
assert "ValueError" in blob, blob[:800]
print("SCRUBBED OK")
'''
        p = run_py(code)
        self.assertIn("SCRUBBED OK", p.stdout, p.stdout[-1500:] + p.stderr[-1500:])
        self.assertRegex(p.stdout, r"EVENTS [1-9]")

    def test_a_broken_dsn_never_stops_the_server(self):
        p = run_py(APP_PRELUDE + "from app.core.monitoring import init_monitoring;print('RESULT', init_monitoring('x', dsn='not a dsn'))")
        self.assertIn("RESULT False", p.stdout, p.stdout + p.stderr[-600:])


class ClientReports(unittest.TestCase):
    """The page reports its own crashes through the engine, so the same allow-list decides what leaves the PC."""

    HOSTILE = {
        "type": "TypeError",
        "message": "patient Mona Hassan 01012345678",
        "route": "/customers/4821?name=Mona",
        "level": "error",
        "frames": [
            {"filename": "http://192.168.1.44:18420/assets/index-abc123.js", "function": "renderSale", "lineno": 42},
            {
                "filename": "C:\\Users\\hala\\AppData\\Local\\Programs\\PharmaCore\\resources\\app.asar\\dist\\main.js",
                "function": "boot",
                "lineno": 9,
            },
        ],
        "user": "hala",
        "cookie": "SESSION=zzz",
        "token": "abc.def.ghi",
    }

    def test_the_page_report_is_scrubbed(self):
        code = (
            APP_PRELUDE
            + "HOSTILE_JSON = "
            + repr(json.dumps(self.HOSTILE))
            + r'''
import json
from sentry_sdk.transport import Transport
sent = []
class Capture(Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            ev = item.get_event()
            if ev is not None:
                sent.append(ev)
from app.core import monitoring
import app.main as m
from fastapi.testclient import TestClient
c = TestClient(m.app, raise_server_exceptions=False)
hostile = json.loads(HOSTILE_JSON)
off = c.post("/api/monitoring/client-event", json=hostile)
assert off.status_code == 204, off.status_code
assert sent == [], sent
assert monitoring.init_monitoring(m.app.version, transport=Capture(), dsn="https://publickey@127.0.0.1:9/1")
on = c.post("/api/monitoring/client-event", json=hostile)
import sentry_sdk
sentry_sdk.flush(timeout=5)
print("OFF", off.status_code, "ON", on.status_code, "EVENTS", len(sent))
blob = json.dumps(sent, ensure_ascii=False)
for s in ["Mona", "01012345678", "192.168.1.44", "hala", "SESSION=zzz", "abc.def.ghi"]:
    assert s not in blob, ("LEAK", s, blob[:1500])
assert "TypeError" in blob, blob[:800]
assert "renderSale" in blob, blob[:800]
assert "assets/index-abc123.js" in blob, blob[:800]
assert "/customers/N" in blob, blob[:800]
big = c.post("/api/monitoring/client-event", content=b"x" * (17 * 1024))
print("BIG", big.status_code)
print("CLIENT SCRUBBED OK")
'''
        )
        p = run_py(code)
        self.assertIn("CLIENT SCRUBBED OK", p.stdout, p.stdout[-1500:] + p.stderr[-1500:])
        self.assertIn("EVENTS 1", p.stdout)
        self.assertIn("BIG 413", p.stdout)

    def test_the_page_report_is_rate_limited(self):
        code = APP_PRELUDE + r'''
from app.core import monitoring
import app.main as m
from fastapi.testclient import TestClient
c = TestClient(m.app, raise_server_exceptions=False)
monitoring.init_monitoring(m.app.version, transport=None, dsn="https://publickey@127.0.0.1:9/1")
codes = [c.post("/api/monitoring/client-event", json={"type": "Error", "frames": []}).status_code for _ in range(31)]
print("FIRST", codes[0], "LAST", codes[-1], "N429", codes.count(429))
'''
        p = run_py(code)
        self.assertIn("FIRST 204", p.stdout, p.stdout[-800:] + p.stderr[-800:])
        self.assertRegex(p.stdout, r"LAST 429 N429 [1-9]")


if __name__ == "__main__":
    unittest.main()
