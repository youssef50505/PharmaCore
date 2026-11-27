"""Background loop for the ETA queue.

Run as its own process (recommended, so a slow ETA never blocks the API):

    python -m app.modules.finance.einvoice_worker

It does nothing until `eta_enabled` and `eta_start_at` are set in Settings and the ETA secrets are in the
environment. Each cycle takes its own database session and never raises, so one bad cycle cannot stop the loop.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

from app.core.database import SessionLocal
from app.modules.finance.einvoice_queue import run_once

log = logging.getLogger("pharmacore.eta.worker")
INTERVAL_SECONDS = int(os.getenv("PHARMACORE_ETA_INTERVAL_SECONDS", "60") or 60)


def run_cycle(client_factory=None, signer_factory=None) -> Optional[dict]:
    db = SessionLocal()
    try:
        return run_once(db, client_factory, signer_factory)
    except Exception:
        db.rollback()
        log.exception("ETA cycle failed")
        return None
    finally:
        db.close()


def main(max_cycles: Optional[int] = None) -> None:
    logging.basicConfig(level=logging.INFO)
    n = 0
    while max_cycles is None or n < max_cycles:
        out = run_cycle()
        if out and any(any(v for v in part.values()) if isinstance(part, dict) else part for part in out.values()):
            log.info("ETA cycle: %s", out)
        n += 1
        if max_cycles is None or n < max_cycles:
            time.sleep(max(5, INTERVAL_SECONDS))


if __name__ == "__main__":
    main()
