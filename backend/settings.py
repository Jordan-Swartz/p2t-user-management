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
    fields (database URL, Auth0 values) as they need them.
  - hide_input_in_errors keeps submitted values out of validation errors, so a
    misconfigured secret added later is never echoed into logs.
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Upper bound for the API title shown in the OpenAPI docs; long enough for any
# reasonable name, short enough to reject accidental junk such as a pasted file.
MAX_APP_NAME_LENGTH = 100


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
