# Vercel entrypoint: exposes the FastAPI app and makes sure tables and demo data exist.
from app.main import app, _apply_safe_sqlite_migrations
from app.core.database import Base, SessionLocal, engine
from app.modules.platform.seed import seed_database

Base.metadata.create_all(bind=engine)
_apply_safe_sqlite_migrations()
_db = SessionLocal()
try:
    seed_database(_db)
finally:
    _db.close()

