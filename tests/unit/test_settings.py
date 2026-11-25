"""
tests/unit/test_settings.py
---------------------------

Settings validation and fail-fast startup:
defaults, environment overrides, rejected values, and that invalid
configuration stops create_app() without echoing the submitted value.

Every Settings() here passes _env_file=None so a developer's local .env can
never change the outcome.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.main import create_app
from backend.settings import MAX_APP_NAME_LENGTH, Settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test without an APP_NAME from the outer environment."""
    monkeypatch.delenv("APP_NAME", raising=False)


def test_defaults_are_valid() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_name == "P2T User Management API"


def test_environment_overrides_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_NAME", "  Review Build  ")

    settings = Settings(_env_file=None)

    # surrounding whitespace is trimmed
    assert settings.app_name == "Review Build"


def test_app_title_comes_from_settings() -> None:
    app = create_app(Settings(_env_file=None, app_name="Custom Title"))

    assert app.title == "Custom Title"


def test_app_name_at_maximum_length_is_accepted() -> None:
    name = "a" * MAX_APP_NAME_LENGTH

    assert Settings(_env_file=None, app_name=name).app_name == name


@pytest.mark.parametrize(
    "invalid_name",
    ["", "   ", "a" * (MAX_APP_NAME_LENGTH + 1)],
    ids=["empty", "whitespace-only", "too-long"],
)
def test_invalid_app_name_is_rejected(monkeypatch: pytest.MonkeyPatch, invalid_name: str) -> None:
    monkeypatch.setenv("APP_NAME", invalid_name)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert error.value.errors()[0]["loc"] == ("app_name",)


def test_invalid_environment_stops_app_startup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # create_app() with no explicit settings reads the environment, as uvicorn does
    monkeypatch.setenv("APP_NAME", "")
    monkeypatch.chdir(tmp_path)  # empty directory: no .env can be picked up

    with pytest.raises(ValidationError):
        create_app()


def test_validation_error_does_not_echo_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    rejected_value = "x" * (MAX_APP_NAME_LENGTH + 1)
    monkeypatch.setenv("APP_NAME", rejected_value)

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert rejected_value not in str(error.value)
