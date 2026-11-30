"""HTTP client for the ETA e-receipt API (authenticate POS, submit receipts, read submission).

Endpoints:
  POST {identity}/connect/token                          https://sdk.invoicing.eta.gov.eg/ereceiptapi/01-authenticate-pos/
  POST {api}/api/v1/receiptsubmissions                   https://sdk.invoicing.eta.gov.eg/ereceiptapi/02-submit-receipt/
  GET  {api}/api/v1/receiptsubmissions/{id}/details      https://sdk.invoicing.eta.gov.eg/ereceiptapi/06-get-receipt-submission/
Throttling and 429/503 handling: https://sdk.invoicing.eta.gov.eg/apigovernance/

Credentials and tokens are never logged and never put into error text.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

from app.modules.finance.einvoice_config import EtaConfig

TOKEN_MARGIN_SECONDS = 120
DEFAULT_RETRY_SECONDS = 60


class EtaRetryableError(Exception):
    """Network problem, throttling, or ETA outage. The same call can be repeated later."""

    def __init__(self, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.retry_after = retry_after


class EtaRejectedError(Exception):
    """ETA refused the call and repeating it unchanged will not help."""

    def __init__(self, message: str, status: int = 400, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class EtaAuthError(Exception):
    """Credentials were refused. Needs the owner to fix the ETA credentials."""


@dataclass
class SubmitResult:
    submission_uuid: str
    accepted: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ReceiptStatus:
    uuid: str
    status: str  # Valid, Invalid, InProgress, Cancelled
    long_id: str = ""
    errors: list[str] = field(default_factory=list)


def _retry_after(resp: httpx.Response) -> Optional[int]:
    raw = resp.headers.get("Retry-After", "")
    return int(raw) if raw.isdigit() else None


def _json(resp: httpx.Response) -> dict[str, Any]:
    """The reply body as a JSON object. A proxy or an ETA outage page that answers 200 with something else is a
    problem to retry later, not a crash that stops the whole queue cycle."""
    try:
        data = resp.json()
    except ValueError:
        raise EtaRetryableError(f"ETA sent an unreadable reply (HTTP {resp.status_code})", _retry_after(resp)) from None
    if not isinstance(data, dict):
        raise EtaRetryableError(f"ETA sent an unexpected reply (HTTP {resp.status_code})", _retry_after(resp))
    return data


def _error_text(resp: httpx.Response) -> tuple[str, str]:
    """(code, message) from a standard ETA error body, without echoing anything we sent."""
    try:
        body = resp.json()
    except ValueError:
        return "", resp.text[:200]
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or err.get("target") or ""), str(err.get("message") or "")[:500]
        return str(err or body.get("code") or ""), str(body.get("message") or body.get("error_description") or "")[:500]
    return "", ""


class EtaClient:
    def __init__(self, cfg: EtaConfig, http: Optional[httpx.Client] = None, clock=time.monotonic):
        self.cfg = cfg
        self._http = http or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))
        self._clock = clock
        self._token = ""
        self._expires_at = 0.0

    # --- authentication -------------------------------------------------
    def authenticate(self) -> None:
        cfg = self.cfg
        if cfg.missing_for_submission():
            raise EtaAuthError("ETA credentials or settings are incomplete")
        headers = {
            "posserial": cfg.pos_serial,
            "pososversion": cfg.os_version,
            "posmodelframework": cfg.model_framework,
            "presharedkey": cfg.preshared_key,
        }
        data = {"grant_type": "client_credentials", "client_id": cfg.client_id, "client_secret": cfg.client_secret}
        try:
            resp = self._http.post(f"{cfg.urls['identity']}/connect/token", headers=headers, data=data)
        except httpx.HTTPError as exc:
            raise EtaRetryableError(f"ETA login unreachable ({type(exc).__name__})") from exc
        if resp.status_code in (429, 503) or resp.status_code >= 500:
            raise EtaRetryableError(f"ETA login unavailable (HTTP {resp.status_code})", _retry_after(resp))
        if resp.status_code != 200:
            code, _ = _error_text(resp)
            raise EtaAuthError(f"ETA refused the POS login: {code or resp.status_code}")
        body = _json(resp)
        token = body.get("access_token")
        if not token:
            raise EtaAuthError("ETA login returned no token")
        self._token = token
        try:
            lifetime = int(body.get("expires_in", 3600))
        except (TypeError, ValueError):
            lifetime = 3600
        self._expires_at = self._clock() + max(0, lifetime - TOKEN_MARGIN_SECONDS)

    def _bearer(self) -> dict[str, str]:
        if not self._token or self._clock() >= self._expires_at:
            self.authenticate()
        return {"Authorization": f"Bearer {self._token}", "Accept": "application/json", "Accept-Language": "en"}

    def _call(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        extra = kwargs.pop("headers", {})
        for attempt in (1, 2):
            headers = {**self._bearer(), **extra}
            try:
                resp = self._http.request(method, url, headers=headers, **kwargs)
            except httpx.HTTPError as exc:
                raise EtaRetryableError(f"ETA unreachable ({type(exc).__name__})") from exc
            if resp.status_code == 401 and attempt == 1:
                self._token = ""  # expired early: log in again once
                continue
            return resp
        return resp  # pragma: no cover

    # --- submit ---------------------------------------------------------
    def submit(self, body: bytes) -> SubmitResult:
        resp = self._call(
            "POST",
            f"{self.cfg.urls['api']}/api/v1/receiptsubmissions",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        if resp.status_code in (200, 202):
            data = _json(resp)
            return SubmitResult(
                submission_uuid=str(data.get("submissionUUID") or data.get("submissionId") or ""),
                accepted=list(data.get("acceptedDocuments") or []),
                rejected=list(data.get("rejectedDocuments") or []),
            )
        code, message = _error_text(resp)
        if resp.status_code == 422 and code.lower() == "duplicatesubmission":
            raise EtaRetryableError("ETA saw the same submission in the last 10 minutes", _retry_after(resp) or 600)
        if resp.status_code in (429, 503) or resp.status_code >= 500 or resp.status_code in (408, 425):
            raise EtaRetryableError(f"ETA busy (HTTP {resp.status_code})", _retry_after(resp))
        if resp.status_code in (401, 403) and code.lower() != "incorrectsubmitter":
            raise EtaAuthError(f"ETA refused the token (HTTP {resp.status_code})")
        raise EtaRejectedError(message or f"HTTP {resp.status_code}", resp.status_code, code)

    # --- status ---------------------------------------------------------
    def get_submission(self, submission_uuid: str, page_size: int = 100) -> list[ReceiptStatus]:
        """Per-receipt status of a submission (all pages)."""
        out: list[ReceiptStatus] = []
        page = 1
        while True:
            resp = self._call(
                "GET",
                f"{self.cfg.urls['api']}/api/v1/receiptsubmissions/{submission_uuid}/details",
                params={"PageNo": page, "PageSize": page_size},
            )
            if resp.status_code in (429, 503) or resp.status_code >= 500:
                raise EtaRetryableError(f"ETA busy (HTTP {resp.status_code})", _retry_after(resp))
            if resp.status_code != 200:
                code, message = _error_text(resp)
                raise EtaRejectedError(message or f"HTTP {resp.status_code}", resp.status_code, code)
            data = _json(resp)
            overall = str(data.get("status") or "")
            for r in data.get("receipts") or []:
                errors = []
                for step in r.get("errors") or []:
                    err = step.get("error") or {}
                    errors.append(f"{err.get('propertyPath', '')} {err.get('errorCode', '')} {err.get('error', '')}".strip())
                out.append(
                    ReceiptStatus(
                        uuid=str(r.get("uuid") or ""),
                        status=str(r.get("status") or overall or "InProgress"),
                        long_id=str(r.get("longId") or ""),
                        errors=errors,
                    )
                )
            total_pages = int((data.get("metadata") or {}).get("totalPages") or 1)
            if page >= total_pages:
                return out
            page += 1
