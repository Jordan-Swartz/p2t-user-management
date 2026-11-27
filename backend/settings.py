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
  - Only settings the code actually uses live here. Later stages add their own
    fields (Auth0 values) as they need them.
  - hide_input_in_errors keeps submitted values out of validation errors, so a
    misconfigured secret is never echoed into logs.
  - DATABASE_URL is required and has no default: the app refuses to start
    rather than guess a database. It is held as a SecretStr so the password
    never appears in a repr, log line or traceback.
"""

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
