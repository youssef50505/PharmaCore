"""ETA client: token reuse and refresh, retry/reject/auth mapping, and replies that are not JSON."""
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.finance import einvoice_client as ec  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402

SETTINGS = {"eta_rin": "123456789", "eta_pos_serial": "POS1", "eta_branch_code": "0", "eta_branch_governorate": "Cairo",
            "eta_branch_region_city": "Nasr City", "eta_branch_street": "Main", "eta_branch_building": "1"}
ENV = {"PHARMACORE_ETA_CLIENT_ID": "id", "PHARMACORE_ETA_CLIENT_SECRET": "secret", "PHARMACORE_ETA_PRESHARED_KEY": "key"}


def client(handler, clock=lambda: 0.0):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ec.EtaClient(load_config(SETTINGS, env=ENV), http, clock)


def routes(api):
    """A handler that answers the token call itself and passes every other call to `api(request)`."""
    calls = {"token": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/connect/token"):
            calls["token"] += 1
            return httpx.Response(200, json={"access_token": f"t{calls['token']}", "expires_in": 3600})
        return api(req)
    return handler, calls


def test_submit_returns_accepted_and_rejected_and_reuses_the_token():
    handler, calls = routes(lambda r: httpx.Response(202, json={"submissionUUID": "S1", "acceptedDocuments": [{"uuid": "a"}],
                                                                "rejectedDocuments": [{"uuid": "b"}]}))
    c = client(handler)
    for _ in range(2):
        res = c.submit(b"{}")
    assert (res.submission_uuid, [d["uuid"] for d in res.accepted], [d["uuid"] for d in res.rejected]) == ("S1", ["a"], ["b"])
    assert calls["token"] == 1


def test_token_is_refreshed_after_it_expires_and_once_after_a_401():
    now = {"t": 0.0}
    seen = []

    def api(req):
        seen.append(req.headers["Authorization"])
        return httpx.Response(401) if len(seen) == 1 else httpx.Response(200, json={"submissionUUID": "S", "acceptedDocuments": []})
    handler, calls = routes(api)
    c = client(handler, lambda: now["t"])
    c.submit(b"{}")
    assert seen == ["Bearer t1", "Bearer t2"] and calls["token"] == 2
    now["t"] = 10_000.0  # past expiry
    c.submit(b"{}")
    assert calls["token"] == 3


@pytest.mark.parametrize("status,exc", [(429, ec.EtaRetryableError), (503, ec.EtaRetryableError), (500, ec.EtaRetryableError),
                                        (403, ec.EtaAuthError), (400, ec.EtaRejectedError)])
def test_submit_maps_http_failures(status, exc):
    handler, _ = routes(lambda r: httpx.Response(status, json={"error": {"code": "x", "message": "m"}}, headers={"Retry-After": "30"}))
    with pytest.raises(exc):
        client(handler).submit(b"{}")


def test_duplicate_submission_is_retried_after_ten_minutes_and_retry_after_is_kept():
    handler, _ = routes(lambda r: httpx.Response(422, json={"error": {"code": "DuplicateSubmission", "message": "dup"}}))
    with pytest.raises(ec.EtaRetryableError) as e:
        client(handler).submit(b"{}")
    assert e.value.retry_after == 600
    handler, _ = routes(lambda r: httpx.Response(429, headers={"Retry-After": "45"}))
    with pytest.raises(ec.EtaRetryableError) as e:
        client(handler).submit(b"{}")
    assert e.value.retry_after == 45


def test_a_reply_that_is_not_json_is_retried_later_not_a_crash():
    handler, _ = routes(lambda r: httpx.Response(200, text="<html>proxy error</html>"))
    with pytest.raises(ec.EtaRetryableError):
        client(handler).submit(b"{}")
    with pytest.raises(ec.EtaRetryableError):
        client(handler).get_submission("S1")
    with pytest.raises(ec.EtaRetryableError):
        client(lambda r: httpx.Response(200, text="not json")).submit(b"{}")  # the login reply itself


def test_get_submission_reads_every_page_and_error_lines():
    def api(req):
        page = int(req.url.params["PageNo"])
        rec = {"uuid": f"u{page}", "status": "Invalid" if page == 2 else "Valid", "longId": f"L{page}",
               "errors": [{"error": {"propertyPath": "x", "errorCode": "E1", "error": "bad"}}] if page == 2 else []}
        return httpx.Response(200, json={"status": "Processed", "receipts": [rec], "metadata": {"totalPages": 2}})
    handler, _ = routes(api)
    out = client(handler).get_submission("S1")
    assert [(r.uuid, r.status) for r in out] == [("u1", "Valid"), ("u2", "Invalid")]
    assert out[1].errors == ["x E1 bad"]


def test_login_refused_is_an_auth_error_without_the_secret_in_the_text():
    c = client(lambda r: httpx.Response(401, json={"error": "invalid_client"}))
    with pytest.raises(ec.EtaAuthError) as e:
        c.authenticate()
    assert "secret" not in str(e.value)
