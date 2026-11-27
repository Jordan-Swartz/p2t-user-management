"""
tests/unit/test_settings.py
---------------------------

Settings validation and fail-fast startup:
defaults, environment overrides, rejected values, and that invalid
configuration stops create_app() without echoing the submitted value
(including the database password inside DATABASE_URL).

Every Settings() here passes _env_file=None so a developer's local .env can
never change the outcome.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.main import create_app
from backend.settings import MAX_APP_NAME_LENGTH, Settings

# syntactically valid URL; nothing in these tests connects to it
VALID_DATABASE_URL = "postgresql+psycopg://app:not-a-real-password@db.invalid:5432/p2t"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test without an APP_NAME and with a known placeholder DATABASE_URL."""
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.setenv("DATABASE_URL", VALID_DATABASE_URL)


def test_defaults_are_valid() -> None:
    """Guards that the built-in defaults form a valid configuration."""
    settings = Settings(_env_file=None)

    assert settings.app_name == "P2T User Management API"


def test_environment_overrides_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards that APP_NAME from the environment wins over the default and is trimmed."""
    monkeypatch.setenv("APP_NAME", "  Review Build  ")

    settings = Settings(_env_file=None)

    # surrounding whitespace is trimmed
    assert settings.app_name == "Review Build"


def test_app_title_comes_from_settings() -> None:
    """Guards that create_app() uses the settings it is given for the OpenAPI title."""
    app = create_app(Settings(_env_file=None, app_name="Custom Title"))

    assert app.title == "Custom Title"


def test_app_name_at_maximum_length_is_accepted() -> None:
    """Boundary: a name exactly at the length limit is valid."""
    name = "a" * MAX_APP_NAME_LENGTH

    assert Settings(_env_file=None, app_name=name).app_name == name


@pytest.mark.parametrize(
    "invalid_name",
    ["", "   ", "a" * (MAX_APP_NAME_LENGTH + 1)],
    ids=["empty", "whitespace-only", "too-long"],
)
def test_invalid_app_name_is_rejected(monkeypatch: pytest.MonkeyPatch, invalid_name: str) -> None:
    """Guards that blank or oversized names fail validation on the app_name field."""
    monkeypatch.setenv("APP_NAME", invalid_name)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert error.value.errors()[0]["loc"] == ("app_name",)


def test_invalid_environment_stops_app_startup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Guards fail-fast startup: bad environment config stops create_app()."""
    # create_app() with no explicit settings reads the environment, as uvicorn does
    monkeypatch.setenv("APP_NAME", "")
    monkeypatch.chdir(tmp_path)  # empty directory: no .env can be picked up

    with pytest.raises(ValidationError):
        create_app()


def test_validation_error_does_not_echo_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards that rejected values are never echoed into error messages (and so logs)."""
    rejected_value = "x" * (MAX_APP_NAME_LENGTH + 1)
    monkeypatch.setenv("APP_NAME", rejected_value)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert rejected_value not in str(error.value)


# --- DATABASE_URL ------------------------------------------------------------


def test_database_url_is_read_from_environment() -> None:
    """Guards that DATABASE_URL reaches the settings unchanged."""
    settings = Settings(_env_file=None)

    assert settings.database_url.get_secret_value() == VALID_DATABASE_URL


def test_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards that the app refuses to start without a database instead of guessing one."""
    monkeypatch.delenv("DATABASE_URL")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert error.value.errors()[0]["loc"] == ("database_url",)


@pytest.mark.parametrize(
    "invalid_url",
    [
        "not a url",
        "sqlite:///p2t.db",
        "postgresql://app:pw@db:5432/p2t",
        "postgresql+psycopg://app:pw@db:5432",
    ],
    ids=["unparseable", "other-database", "default-driver", "no-database-name"],
)
def test_unsupported_database_url_is_rejected(
    monkeypatch: pytest.MonkeyPatch, invalid_url: str
) -> None:
    """Guards that only postgresql+psycopg URLs naming a database are accepted."""
    monkeypatch.setenv("DATABASE_URL", invalid_url)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert error.value.errors()[0]["loc"] == ("database_url",)


def test_database_password_is_not_exposed() -> None:
    """Guards that the password stays out of repr/str output and validation errors."""
    settings = Settings(_env_file=None)

    assert "not-a-real-password" not in repr(settings)
    assert "not-a-real-password" not in str(settings.database_url)


def test_rejected_database_url_is_not_echoed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards that a rejected URL (with its password) never appears in the error text."""
    monkeypatch.setenv("DATABASE_URL", "mysql://app:leaky-password@db:3306/p2t")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "leaky-password" not in str(error.value)
