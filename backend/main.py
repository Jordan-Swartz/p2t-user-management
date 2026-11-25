"""
backend/main.py
---------------

Application entry point:
Builds the FastAPI app and wires routers into it. Holds no business logic;
endpoints live in backend/routes/, configuration in backend/settings.py,
database plumbing in backend/db.py.

Run with:  uv run --locked uvicorn backend.main:app   (needs DATABASE_URL)

Flow:
  uvicorn imports backend.main:app
        |
        v   1. load and validate Settings (invalid config stops startup here)
        |
        v   2. build the database engine and session factory (no connection yet)
        |
        v   3. create the FastAPI app (title shown in /docs and /openapi.json)
        |
        v   4. include the route modules
  ASGI app served by uvicorn

Lifecycle:
  The app owns its Engine: it is created here and disposed when the app shuts
  down (lifespan), which closes every pooled connection.

Tests call create_app() with their own Settings, so they never depend on the
developer's environment or .env file.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.db import create_db_engine, create_session_factory
from backend.routes import health
from backend.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """
    Build the FastAPI application.

    settings: explicit settings (tests); None loads them from the environment.
    Raises pydantic.ValidationError if the environment holds invalid values.
    """
    # 1. load and validate configuration before anything else is built
    if settings is None:
        settings = Settings()

    # 2. database engine and per-request session factory (lazy: nothing connects yet)
    engine = create_db_engine(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Dispose the engine's connection pool when the app shuts down."""
        yield
        engine.dispose()

    # 3. create the app
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)

    # 4. wire the routes
    app.include_router(health.router)

    return app


# module-level app for `uvicorn backend.main:app`
app = create_app()
