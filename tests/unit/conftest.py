"""
tests/unit/conftest.py
----------------------

Configuration isolation for unit tests:
Unit tests must give the same result on any machine, so none of them may see
the developer's shell variables or the repository's .env file.

Flow (before every unit test, undone after it by monkeypatch):
  developer environment + repo .env
        |
        v   1. remove every environment variable Settings would read
        |      (any letter case: pydantic-settings matches names case-insensitively)
        |
        v   2. set DATABASE_URL to a placeholder nothing listens on, and the
        |      Auth0 settings to the synthetic test tenant (never contacted:
        |      tests that verify tokens inject their own key resolver)
        |
        v   3. run the test from an empty temporary directory, so even a
        |      Settings() that reads .env finds none
  the test builds its own Settings / create_app(...)
"""

import os
from pathlib import Path

import pytest

from backend.settings import Settings
from tests.support.tokens import TEST_AUTH0_AUDIENCE, TEST_AUTH0_DOMAIN

# placeholder only: port 9 (discard) on loopback, nothing listens there
UNIT_DATABASE_URL = "postgresql+psycopg://unit:unit@127.0.0.1:9/unit_tests_never_connect"
# lower-case field names; environment variables match them case-insensitively
SETTINGS_FIELD_NAMES = frozenset(Settings.model_fields)


@pytest.fixture(autouse=True)
def isolated_settings_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Hide the developer's settings variables and .env from every unit test."""
    # 1.
    for name in list(os.environ):
        if name.lower() in SETTINGS_FIELD_NAMES:
            monkeypatch.delenv(name)
    # 2.
    monkeypatch.setenv("DATABASE_URL", UNIT_DATABASE_URL)
    monkeypatch.setenv("AUTH0_DOMAIN", TEST_AUTH0_DOMAIN)
    monkeypatch.setenv("AUTH0_AUDIENCE", TEST_AUTH0_AUDIENCE)
    # 3.
    monkeypatch.chdir(tmp_path)
