"""Alembic environment. Uses the same engine and models as the application."""
from logging.config import fileConfig

from alembic import context

from app.core.database import Base, IS_SQLITE, engine
from app import models  # noqa: F401  (registers every table on Base.metadata)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=str(engine.url), target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=IS_SQLITE)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # A caller (tests, tooling) may hand in its own connection to migrate a private database.
    provided = config.attributes.get("connection")
    if provided is not None:
        context.configure(connection=provided, target_metadata=target_metadata,
                          render_as_batch=IS_SQLITE, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    with engine.connect() as connection:
        if IS_SQLITE:
            # sqlite table rebuilds (batch mode) need FK enforcement off; must be set outside a transaction
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        context.configure(connection=connection, target_metadata=target_metadata,
                          render_as_batch=IS_SQLITE, compare_type=True)
        try:
            with context.begin_transaction():
                context.run_migrations()
            connection.commit()  # SQLAlchemy 2 autobegins: without this the version row is rolled back on close
        finally:
            if IS_SQLITE:
                # the connection goes back to the pool: it must not keep foreign keys off for the app
                connection.rollback()
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
