# Vercel entrypoint: exposes the FastAPI app and makes sure tables and demo data exist.
from app.main import app
from app.core.schema_guard import assert_schema_current
from app.core.database import Base, SessionLocal, engine
from app.modules.platform.seed import seed_database

Base.metadata.create_all(bind=engine)
assert_schema_current()  # demo database: built by create_all above; an old one needs `python -m app.safe_upgrade`
_db = SessionLocal()
try:
    seed_database(_db)
finally:
    _db.close()

