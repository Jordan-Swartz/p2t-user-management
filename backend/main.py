"""
backend/main.py
---------------

Application entry point:
Builds the FastAPI app and wires routers into it. Holds no business logic;
endpoints live in backend/routes/, configuration in backend/settings.py,
database plumbing in backend/db.py, error mapping in backend/errors.py and
request context/logging in backend/middleware.py.

Run with:  uv run --locked uvicorn --factory backend.main:create_app
           (needs DATABASE_URL, AUTH0_DOMAIN and AUTH0_AUDIENCE)

Nothing is built at import time: there is no module-level `app`. Uvicorn's
--factory flag calls create_app() once at startup, so importing this module
(as tests and tools do) never reads the environment or .env, configures
logging or creates an engine.

Flow:
  uvicorn --factory calls create_app()
        |
        v   1. load and validate Settings (invalid config stops startup here)
        |
        v   2. switch logging to structured JSON on stdout
        |
        v   3. build the database engine and session factory (no connection yet)
        |
        v   3b. build the access-token verifier for the configured Auth0
        |      tenant (keys are fetched on first use, not at startup)
        |
        v   4. create the FastAPI app (title shown in /docs and /openapi.json)
        |
        v   5. register error handlers and the request-context middleware
        |
        v   6. include the route modules
  ASGI app served by uvicorn

Lifecycle:
  The app owns its Engine: it is created here and disposed when the app shuts
  down (lifespan), which closes every pooled connection.

Tests call create_app() with their own Settings, so they never depend on the
developer's environment or .env file (see tests/unit/conftest.py). They also
pass key_resolver: public keys of locally generated test key pairs, so tokens
signed in the tests go through the same verifier as Auth0's. The production
entry point passes nothing and always uses the tenant's JWKS; there is no
setting that disables or short-circuits verification.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.auth import AccessTokenVerifier, JwksKeyResolver, SigningKeyResolver
from backend.db import create_db_engine, create_session_factory
from backend.errors import register_error_handlers
from backend.logging_config import configure_logging
from backend.middleware import RequestContextMiddleware
from backend.routes import health, ui, users
from backend.settings import Settings


def create_app(
    settings: Settings | None = None, *, key_resolver: SigningKeyResolver | None = None
) -> FastAPI:
    """
    Build the FastAPI application.

    settings: explicit settings (tests); None loads them from the environment.
    key_resolver: source of token signing keys (tests); None uses the JWKS of
    the configured Auth0 tenant.
    Raises pydantic.ValidationError if the environment holds invalid values.
    """
    # 1. load and validate configuration before anything else is built
    if settings is None:
        settings = Settings()

    # 2.
    configure_logging()

    # 3. database engine and per-request session factory (lazy: nothing connects yet)
    engine = create_db_engine(settings)

    # 3b. issuer, audience and JWKS URL all come from validated settings
    if key_resolver is None:
        key_resolver = JwksKeyResolver(settings.auth0_jwks_url)
    token_verifier = AccessTokenVerifier(
        issuer=settings.auth0_issuer,
        audience=settings.auth0_audience,
        key_resolver=key_resolver,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Dispose the engine's connection pool when the app shuts down."""
        yield
        engine.dispose()

    # 4. create the app
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.token_verifier = token_verifier

    # 5. domain/validation errors -> JSON; the middleware turns anything
    #    unexpected into a safe 500 and logs every request with its ID
    register_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    # 6. wire the routes
    app.include_router(health.router)
    app.include_router(users.router)
    ui.install_ui(app, settings)

    return app
