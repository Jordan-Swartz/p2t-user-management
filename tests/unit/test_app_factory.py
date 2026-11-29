"""
tests/unit/test_app_factory.py
------------------------------

Regression tests for import-time initialization and test-configuration
isolation:

  - importing backend.main builds nothing (no module-level app), so it works
    with no DATABASE_URL and ignores a broken .env in the working directory
  - the unit-test fixture (tests/unit/conftest.py) hides the developer's
    settings variables and .env
  - a unit test run with a hostile developer environment still passes
"""

import os
import subprocess
import sys
from pathlib import Path

from backend.settings import Settings
from tests.support.tokens import TEST_AUTH0_AUDIENCE, TEST_AUTH0_DOMAIN
from tests.unit.conftest import SETTINGS_FIELD_NAMES, UNIT_DATABASE_URL

REPO_ROOT = Path(__file__).resolve().parents[2]
# values a developer might have locally; none may reach a unit test
HOSTILE_ENV = {
    "DATABASE_URL": "postgresql+psycopg://dev:Zelda-Leak-Marker@prod.invalid:5432/prod",
    "database_url": "not a url",
    "APP_NAME": "",
    "AUTH0_DOMAIN": "https://attacker.invalid/path",
    "AUTH0_AUDIENCE": "",
}
# bound for each child Python process, so a hang fails the test instead
SUBPROCESS_TIMEOUT_SECONDS = 60


def _child_env(**overrides: str) -> dict[str, str]:
    """helper: the current environment minus settings variables, plus overrides."""
    env = {
        name: value
        for name, value in os.environ.items()
        if name.lower() not in SETTINGS_FIELD_NAMES
    }
    env["PYTHONPATH"] = str(REPO_ROOT)
    env.update(overrides)
    return env


def test_importing_main_builds_no_app(tmp_path: Path) -> None:
    """Guards that importing backend.main reads no config and creates no app or engine."""
    # a broken .env in the working directory would fail Settings() if it were read
    (tmp_path / ".env").write_text("APP_NAME=\nDATABASE_URL=not-a-url\n")
    code = "import backend.main as m; assert not hasattr(m, 'app'); print('imported')"

    result = subprocess.run(  # noqa: S603 - fixed interpreter and arguments
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "imported"


def test_unit_fixture_hides_developer_settings() -> None:
    """Guards the autouse fixture: no developer variables, placeholder URL, no .env in cwd."""
    assert os.environ["DATABASE_URL"] == UNIT_DATABASE_URL
    assert "APP_NAME" not in os.environ
    assert not (Path.cwd() / ".env").exists()
    # even a Settings() that reads .env sees only the placeholder and defaults
    settings = Settings()
    assert settings.database_url.get_secret_value() == UNIT_DATABASE_URL
    assert settings.app_name == "P2T User Management API"
    assert settings.auth0_domain == TEST_AUTH0_DOMAIN
    assert settings.auth0_audience == TEST_AUTH0_AUDIENCE


def test_unit_tests_pass_with_hostile_developer_environment() -> None:
    """Guards end to end that a developer's settings variables cannot change unit results."""
    # pytest-in-pytest: run two existing unit modules as a developer would
    result = subprocess.run(  # noqa: S603 - fixed interpreter and arguments
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/unit/test_health.py",
            "tests/unit/test_settings.py",
        ],
        cwd=REPO_ROOT,
        env=_child_env(**HOSTILE_ENV),
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        check=False,
    )

    assert result.returncode == 0, result.stdout[-2000:]
    assert "Zelda-Leak-Marker" not in result.stdout
