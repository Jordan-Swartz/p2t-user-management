"""
backend/main.py
---------------

Application entry point:
Builds the FastAPI app and wires routers into it. Holds no business logic;
endpoints live in backend/routes/, configuration in backend/settings.py.

Run with:  uv run --locked uvicorn backend.main:app

Flow:
  uvicorn imports backend.main:app
        |
        v   1. load and validate Settings (invalid config stops startup here)
        |
        v   2. create the FastAPI app (title shown in /docs and /openapi.json)
        |
        v   3. include the route modules
  ASGI app served by uvicorn

Tests call create_app() with their own Settings, so they never depend on the
developer's environment or .env file.
"""

from fastapi import FastAPI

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

    # 2. create the app
    app = FastAPI(title=settings.app_name)

    # 3. wire the routes
    app.include_router(health.router)

    return app


# module-level app for `uvicorn backend.main:app`
app = create_app()
