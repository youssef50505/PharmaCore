"""Time the medicine and customer search endpoints against DATABASE_URL (run perf_seed.sql first).

Usage: DATABASE_URL=... python scripts/perf_search.py [runs]
Prints best/worst seconds and response size per request. Used for the before/after numbers in docs/performance-review.md.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

runs = int(next((a for a in sys.argv[1:] if a.isdigit()), 3))
c = TestClient(app)
r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
h = {"Authorization": f"Bearer {r.json()['access_token']}"}
cases = [
    ("medicines, no search (first page)", "/api/medicines", {}),
    ("medicines, no search, limit=50", "/api/medicines", {"limit": 50}),
    ("medicines, english substring", "/api/medicines", {"search": "Med 4999"}),
    ("medicines, english substring limit=50", "/api/medicines", {"search": "Med 4999", "limit": 50}),
    ("medicines, arabic substring", "/api/medicines", {"search": "دواء 1234"}),
    ("medicines, ingredient", "/api/medicines", {"search": "ingredient 27", "limit": 50}),
    ("medicines, barcode part", "/api/medicines", {"search": "000012345", "limit": 50}),
    ("customers, arabic name", "/api/customers", {"search": "عميل 777"}),
    ("customers, phone part", "/api/customers", {"search": "0100012"}),
    ("customers, address", "/api/customers", {"search": "شارع 450"}),
]
print(f"{'case':44} {'status':>6} {'best s':>8} {'worst s':>8} {'KB':>7} {'rows':>6}")
for name, path, params in cases:
    ts = []
    for _ in range(runs):
        t = time.perf_counter()
        resp = c.get(path, params=params, headers=h)
        ts.append(time.perf_counter() - t)
    n = len(resp.json()) if resp.status_code == 200 else -1
    print(f"{name:44} {resp.status_code:>6} {min(ts):8.3f} {max(ts):8.3f} {len(resp.content)/1024:7.0f} {n:>6}")
