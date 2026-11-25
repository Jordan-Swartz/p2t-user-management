"""
migrations/env.py
-----------------

Alembic runtime environment: connects to DATABASE_URL and applies migrations.

Called by the `alembic` CLI (container entrypoint, README commands) and by the
integration-test setup. Only online mode (a live connection) is supported;
the project never generates offline SQL scripts.

Flow:
  alembic upgrade head
        |
        v   1. read and validate DATABASE_URL via backend.settings.Settings
        |
        v   2. open one connection (NullPool: nothing is kept after the run)
        |
        v   3. run pending migrations inside a single transaction
  exit 0, or a non-zero exit that stops the container before the API starts
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from backend.models import Base
from backend.settings import Settings

config = context.config

# Alembic's logging setup from alembic.ini, unless a caller (tests) opted out
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# metadata for `alembic revision --autogenerate` comparisons
target_metadata = Base.metadata


def run_migrations_online() -> None:
    """Apply migrations over a single short-lived connection."""
    # 1. same validated setting the app uses
    database_url = Settings().database_url.get_secret_value()

    # 2. NullPool: a one-off connection that is closed when the run ends
    engine = create_engine(database_url, poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        # 3. PostgreSQL has transactional DDL: a failed migration leaves no partial schema
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) migrations are not supported; run against a database.")

run_migrations_online()
