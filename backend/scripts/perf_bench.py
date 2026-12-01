"""Time the heavy read endpoints against whatever DATABASE_URL points at (see docs/performance-review.md).

Usage: DATABASE_URL=... python scripts/perf_bench.py [--setup] [runs]
--setup creates the schema and the demo seed first. The bulk data comes from scripts/perf_seed.sql.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

if "--setup" in sys.argv:
    from app.modules.platform.seed import seed_database
    # The demo seed is opt-in since the first-run wizard shipped; --setup rebuilds the schema anyway,
    # and the admin login below comes from that seed.
    os.environ["PHARMACORE_DEMO_DATA"] = "1"
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    print("schema + demo seed done")
    sys.exit(0)

runs = int(next((a for a in sys.argv[1:] if a.isdigit()), 3))
c = TestClient(app)
r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
h = {"Authorization": f"Bearer {r.json()['access_token']}"}
paths = [
    "/api/dashboard/summary", "/api/kpi/owner", "/api/kpi/owner-digest", "/api/finance/summary",
    "/api/finance/daily-closing", "/api/reports/profit-loss", "/api/reports/product-movement",
    "/api/reports/analytics", "/api/reports/employee-sales", "/api/reports/branch-comparison",
    "/api/reports/expiry-by-branch", "/api/expirations", "/api/reports/export",
    "/api/medicines", "/api/sales", "/api/security/audit-logs",
]
print(f"{'endpoint':42} {'status':>6} {'best s':>8} {'worst s':>8} {'KB':>7}")
for p in paths:
    ts = []
    for _ in range(runs):
        t = time.perf_counter()
        resp = c.get(p, headers=h)
        ts.append(time.perf_counter() - t)
    print(f"{p:42} {resp.status_code:>6} {min(ts):8.3f} {max(ts):8.3f} {len(resp.content)/1024:7.0f}")
