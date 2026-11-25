"""
backend/db.py
-------------

Database engine and request-scoped sessions.

create_app() (backend/main.py) builds one Engine per app with create_engine()
and stores a session factory on app.state. Routes receive a Session through the
get_session() dependency; the user service owns commit/rollback.

Flow (one request):
  route declares `session: Session = Depends(get_session)`
        |
        v   1. open a Session from the app's session factory
        |
        v   2. route calls the service; the service commits or rolls back
        |
        v   3. after the response, close the Session: any uncommitted work is
        |      rolled back and the connection returns to the pool
  connection reused by the next request

Lifecycle:
  - The Engine (and its connection pool) lives as long as the app and is
    disposed in the app's lifespan shutdown.
  - A Session lives for exactly one request and is always closed, including
    when the route raises, so connections cannot leak.

Safety and bounds:
  - hide_parameters keeps bound values (names, ages) out of SQLAlchemy error
    messages and logs.
  - pool_pre_ping replaces connections the database dropped (e.g. after a
    database restart) instead of failing the next request.
  - connect, statement and pool-wait timeouts keep a slow or unreachable
    database from hanging requests and /readyz.
"""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from backend.settings import Settings

# Seconds libpq waits to establish a TCP connection before giving up.
CONNECT_TIMEOUT_SECONDS = 3
# Server-side cap on any single statement; every query here is a simple
# key lookup or insert, so anything slower indicates a problem.
STATEMENT_TIMEOUT_MS = 5_000
# Seconds a request waits for a free pooled connection before failing.
POOL_TIMEOUT_SECONDS = 5


def create_db_engine(settings: Settings) -> Engine:
    """Build the app's Engine; no connection is opened until first use."""
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        hide_parameters=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        },
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build the per-app Session factory bound to the engine."""
    # expire_on_commit=False: the service returns the committed ORM object and
    # the route serializes it after commit, without a second SELECT.
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency: yield one Session for this request and always close it."""
    # 1. open a session from the factory create_app() stored on app.state
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    with session_factory() as session:
        # 2. the route and service run while the dependency is suspended here
        yield session
    # 3. leaving the `with` block closes the session (rolls back anything uncommitted)


def check_database_connection(engine: Engine) -> None:
    """Run a trivial query; raises if the database cannot be reached in time."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
