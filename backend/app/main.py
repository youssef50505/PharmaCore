import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text

from .database import IS_SQLITE, Base, SessionLocal, engine
from .routers import admin, core, operations
from .seed import seed_database


def _apply_safe_sqlite_migrations():
    """Add newly introduced columns cleanly on existing local SQLite databases without losing data."""
    if not IS_SQLITE:
        return
    insp = inspect(engine)
    with engine.begin() as conn:
        if "medicine_batches" in insp.get_table_names():
            cols = {c["name"] for c in insp.get_columns("medicine_batches")}
            if "selling_price" not in cols:
                conn.execute(text("ALTER TABLE medicine_batches ADD COLUMN selling_price FLOAT"))
            if "purchase_order_id" not in cols:
                conn.execute(text("ALTER TABLE medicine_batches ADD COLUMN purchase_order_id INTEGER"))
        if "sales" in insp.get_table_names():
            cols = {c["name"] for c in insp.get_columns("sales")}
            if "idempotency_key" not in cols:
                conn.execute(text("ALTER TABLE sales ADD COLUMN idempotency_key VARCHAR(120)"))
                conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_sales_idempotency_key ON sales (idempotency_key)"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _apply_safe_sqlite_migrations()
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="PharmaCore — Complete Pharmacy Management System API",
    version="1.0.1",
    lifespan=lifespan,
)

allowed_origins_env = os.getenv(
    "PHARMACORE_CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
)
allowed_origins = [o.strip() for o in allowed_origins_env.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(core.router)
app.include_router(operations.router)
app.include_router(admin.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "system": "PharmaCore v1.0.1", "mode": "pharmacy-management-v1"}
