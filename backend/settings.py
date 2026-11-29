"""
backend/settings.py
-------------------

Validated application settings:
The one place configuration is read from the environment. backend/main.py
loads it once while building the app; nothing else reads os.environ directly.

Flow:
  environment variables (optionally a local, untracked .env file)
        |
        v   1. Settings() reads and validates every field
        |
        v   2. invalid value? pydantic raises ValidationError, so the app
        |      fails at startup instead of running misconfigured
  typed Settings object, passed to create_app()

Notes:
  - Only settings the code actually uses live here.
  - hide_input_in_errors keeps submitted values out of validation errors, so a
    misconfigured secret is never echoed into logs.
  - DATABASE_URL is required and has no default: the app refuses to start
    rather than guess a database. It is held as a SecretStr so the password
    never appears in a repr, log line or traceback.
  - AUTH0_DOMAIN and AUTH0_AUDIENCE are required too: without them the API
    could not verify any access token, so it refuses to start (fail closed).
    Both are public values, not secrets. The token issuer and the JWKS URL
    are derived from the domain (always https), so a token can never choose
    where its verification keys come from.
"""

import re

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

# Upper bound for the API title shown in the OpenAPI docs; long enough for any
# reasonable name, short enough to reject accidental junk such as a pasted file.
MAX_APP_NAME_LENGTH = 100

# The only SQLAlchemy dialect+driver the app is built and tested against
# (PostgreSQL through Psycopg 3); anything else is a configuration mistake.
REQUIRED_DATABASE_DRIVER = "postgresql+psycopg"

# A bare DNS host name such as "p2t-demo.us.auth0.com" (lower-cased first):
# dot-separated labels of letters, digits and inner hyphens, alphabetic TLD.
# Rejects schemes, paths, ports and whitespace, so the derived https issuer
# and JWKS URLs cannot be redirected by a malformed value.
AUTH0_DOMAIN_PATTERN = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
)
# Auth0 API identifiers are short URIs or names; this bound only rejects junk.
MAX_AUTH0_AUDIENCE_LENGTH = 600


class Settings(BaseSettings):
    """
    Application settings, read from environment variables (or .env).

    Field names map to upper-case variable names, e.g. app_name <- APP_NAME.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # a shared .env may hold variables for other tools (e.g. Compose later)
        extra="ignore",
        hide_input_in_errors=True,
        str_strip_whitespace=True,
    )

    # API title in the generated OpenAPI document (/docs, /openapi.json)
    app_name: str = Field(
        default="P2T User Management API",
        min_length=1,
        max_length=MAX_APP_NAME_LENGTH,
    )

    # SQLAlchemy URL, e.g. postgresql+psycopg://user:password@db:5432/p2t
    database_url: SecretStr

    @field_validator("database_url")
    @classmethod
    def require_postgres_psycopg_url(cls, value: SecretStr) -> SecretStr:
        """Reject URLs that SQLAlchemy cannot parse or that use another driver."""
        try:
            url = make_url(value.get_secret_value())
        except ArgumentError:
            # message deliberately omits the value, which contains the password
            raise ValueError("must be a valid SQLAlchemy database URL") from None
        if url.drivername != REQUIRED_DATABASE_DRIVER:
            raise ValueError(f"must use the {REQUIRED_DATABASE_DRIVER}:// scheme")
        if not url.database:
            raise ValueError("must name a database")
        return value

    # Auth0 tenant (or custom domain) host name, e.g. p2t-demo.us.auth0.com
    auth0_domain: str

    # identifier of the Auth0 API the access tokens must be issued for
    auth0_audience: str = Field(min_length=1, max_length=MAX_AUTH0_AUDIENCE_LENGTH)

    # Public PKCE SPA identifier. API-only installations can omit it.
    auth0_spa_client_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")

    @field_validator("auth0_domain")
    @classmethod
    def require_bare_host_name(cls, value: str) -> str:
        """Accept only a bare host name; https and the paths are added by the app."""
        domain = value.lower()
        if not AUTH0_DOMAIN_PATTERN.fullmatch(domain):
            raise ValueError("must be a bare host name such as your-tenant.us.auth0.com")
        return domain

    @field_validator("auth0_audience")
    @classmethod
    def reject_whitespace_in_audience(cls, value: str) -> str:
        """Reject audiences containing whitespace, which no Auth0 API identifier has."""
        if any(character.isspace() for character in value):
            raise ValueError("must not contain whitespace")
        return value

    @property
    def auth0_issuer(self) -> str:
        """Exact `iss` claim Auth0 puts in its tokens (note the trailing slash)."""
        return f"https://{self.auth0_domain}/"

    @property
    def auth0_jwks_url(self) -> str:
        """The tenant's public signing keys (JSON Web Key Set)."""
        return f"https://{self.auth0_domain}/.well-known/jwks.json"
