"""
tests/integration/conftest.py
-----------------------------

Real-PostgreSQL fixtures for the integration suite.

Run through Compose (see README):
  docker compose -p p2t-test --profile test run --build --rm test

Flow:
  pytest session starts
        |
        v   1. read DATABASE_URL from the environment (never .env) and refuse
        |      to continue unless it is set and the database name ends in
        |      "_test", so the suite can never wipe demo data
        |
        v   2. apply the Alembic migrations (the same ones the API container
        |      runs), so the tests exercise the real schema
        |
        v   3. before every test, TRUNCATE users and restart its identity,
        |      so tests are independent of each other and of earlier runs
        |
        v   4. each test gets a TestClient around a freshly built app; the
        |      `with` block runs the app lifespan, which disposes its engine.
        |      The app trusts only the in-memory test signing key
        |      (tests/support/tokens.py) and the client sends an
        |      Administrator token by default; tests about roles override it
  session ends: the engine is disposed; db-test's tmpfs data is discarded
  by `docker compose ... down -v`
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from backend.db import create_db_engine
from backend.settings import Settings
from tests.support.tokens import admin_client

# Guard against pointing the suite at a non-disposable database.
REQUIRED_DATABASE_SUFFIX = "_test"
ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
_NEEDS_TEST_DATABASE = (
    "Integration tests need DATABASE_URL to name a disposable database ending in "
    f"'{REQUIRED_DATABASE_SUFFIX}'. Run them with: "
    "docker compose -p p2t-test --profile test run --build --rm test"
)


@pytest.fixture(scope="session")
def settings() -> Settings:
    """Settings from the environment, refusing any database not named *_test."""
    # 1. environment only (never .env): the test container sets DATABASE_URL
    try:
        settings = Settings(_env_file=None)
    except ValidationError:
        pytest.fail(_NEEDS_TEST_DATABASE, pytrace=False)
    database = make_url(settings.database_url.get_secret_value()).database or ""
    if not database.endswith(REQUIRED_DATABASE_SUFFIX):
        pytest.fail(_NEEDS_TEST_DATABASE, pytrace=False)
    return settings


@pytest.fixture(scope="session")
def alembic_config(settings: Settings) -> Config:
    """Alembic config for the repo's migrations; env.py reads DATABASE_URL itself."""
    config = Config(str(ALEMBIC_INI))
    # keep pytest's logging setup instead of alembic.ini's
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def engine(settings: Settings, alembic_config: Config) -> Iterator[Engine]:
    """Migrated database engine shared by the session's direct SQL checks."""
    # 2.
    command.upgrade(alembic_config, "head")
    engine = create_db_engine(settings)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_users(engine: Engine) -> None:
    """Empty the users table and restart IDs before every test."""
    # 3.
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE users RESTART IDENTITY"))


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    """TestClient around a fresh app on the test database, sending an Administrator token."""
    # 4.
    with admin_client(settings) as test_client:
        yield test_client
