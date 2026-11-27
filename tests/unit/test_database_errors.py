"""
tests/unit/test_database_errors.py
----------------------------------

503 vs 500 for database failures, without a database:

  - is_database_unavailable() says "unavailable" only for connection-level
    failures (no SQLSTATE, class 08, server shutdown/start-up, a connection
    SQLAlchemy invalidated, pool checkout timeout); statement timeouts,
    deadlocks, SQL errors and ordinary exceptions are not
  - through the app, those failures return a generic 503 and every other
    failure keeps the generic 500; neither leaks the exception message, and
    the log line matches X-Request-ID
"""

import json
import logging
from collections.abc import Callable

import psycopg
import psycopg.errors
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from backend.errors import is_database_unavailable
from backend.main import create_app
from backend.settings import Settings

# distinctive synthetic value; any appearance in a response or log line is a leak
LEAK_MARKER = "Zelda-Leak-Marker"


def _wrapped(error_class: type, driver_error: Exception, **kwargs: bool) -> Exception:
    """helper: wrap a psycopg error the way SQLAlchemy does when a statement fails."""
    # the statement text carries the marker, as real SQL text could carry values
    return error_class(f"statement mentioning {LEAK_MARKER}", {}, driver_error, **kwargs)


# factories, so every test raises a fresh exception with its own traceback
UNAVAILABLE: dict[str, Callable[[], Exception]] = {
    "connection-refused": lambda: _wrapped(OperationalError, psycopg.OperationalError(LEAK_MARKER)),
    "connection-failure-08006": lambda: _wrapped(
        OperationalError, psycopg.errors.ConnectionFailure()
    ),
    "admin-shutdown-57P01": lambda: _wrapped(OperationalError, psycopg.errors.AdminShutdown()),
    "crash-shutdown-57P02": lambda: _wrapped(OperationalError, psycopg.errors.CrashShutdown()),
    "cannot-connect-now-57P03": lambda: _wrapped(
        OperationalError, psycopg.errors.CannotConnectNow()
    ),
    "invalidated-connection": lambda: _wrapped(
        ProgrammingError, psycopg.ProgrammingError(), connection_invalidated=True
    ),
    "pool-timeout": lambda: PoolTimeoutError("QueuePool limit reached"),
}
NOT_UNAVAILABLE: dict[str, Callable[[], Exception]] = {
    "statement-timeout-57014": lambda: _wrapped(OperationalError, psycopg.errors.QueryCanceled()),
    "deadlock-40P01": lambda: _wrapped(OperationalError, psycopg.errors.DeadlockDetected()),
    "undefined-table": lambda: _wrapped(ProgrammingError, psycopg.errors.UndefinedTable()),
    "check-violation": lambda: _wrapped(IntegrityError, psycopg.errors.CheckViolation()),
    "plain-runtime-error": lambda: RuntimeError(LEAK_MARKER),
}


# --- classification ----------------------------------------------------------------


@pytest.mark.parametrize("make", UNAVAILABLE.values(), ids=UNAVAILABLE.keys())
def test_connectivity_failures_are_unavailable(make: Callable[[], Exception]) -> None:
    """Guards that every 'database cannot be reached' shape is classified for a 503."""
    assert is_database_unavailable(make()) is True


@pytest.mark.parametrize("make", NOT_UNAVAILABLE.values(), ids=NOT_UNAVAILABLE.keys())
def test_other_failures_are_not_unavailable(make: Callable[[], Exception]) -> None:
    """Guards that statement, data and code errors are not mistaken for an outage."""
    assert is_database_unavailable(make()) is False


# --- HTTP responses and logs -------------------------------------------------------


@pytest.fixture
def app() -> FastAPI:
    """App with a test-only route that raises the exception named in its path."""
    application = create_app(Settings(_env_file=None))
    known = {**UNAVAILABLE, **NOT_UNAVAILABLE}

    @application.get("/test-only/raise/{name}")
    def raise_named(name: str) -> None:
        """helper: raise one of the sample exceptions from inside a route."""
        raise known[name]()

    return application


@pytest.mark.parametrize("name", UNAVAILABLE.keys())
def test_unreachable_database_returns_generic_503(app: FastAPI, name: str) -> None:
    """Guards that a database outage is a 503 with a generic body and no leaked values."""
    response = TestClient(app).get(f"/test-only/raise/{name}")

    assert response.status_code == 503
    assert response.json() == {"detail": "Service temporarily unavailable"}
    assert response.headers["X-Request-ID"]
    assert LEAK_MARKER not in response.text


@pytest.mark.parametrize("name", NOT_UNAVAILABLE.keys())
def test_other_failures_keep_generic_500(app: FastAPI, name: str) -> None:
    """Guards that only connectivity failures become 503; everything else stays 500."""
    response = TestClient(app).get(f"/test-only/raise/{name}")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert LEAK_MARKER not in response.text


def test_503_log_is_sanitized_and_matches_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    """Guards that the outage log line has types and frames, no message, and the request's ID."""
    # build the app inside the test so its JSON handler writes to the captured stdout
    application = create_app(Settings(_env_file=None))

    @application.get("/test-only/outage")
    def outage() -> None:
        """helper: fail the way an unreachable database does, with a value in the message."""
        raise UNAVAILABLE["connection-refused"]()

    client = TestClient(application)
    capsys.readouterr()

    response = client.get("/test-only/outage")

    output = capsys.readouterr().out
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    lines = [line for line in lines if line["logger"].startswith("backend.")]
    [error] = [line for line in lines if line["message"] == "database unavailable"]
    [request_line] = [line for line in lines if line["message"] == "request completed"]
    assert error["level"] == "ERROR"
    assert error["request_id"] == response.headers["X-Request-ID"] == request_line["request_id"]
    assert error["exception_type"] == "sqlalchemy.exc.OperationalError"
    assert any("in outage" in frame for frame in error["frames"])
    assert request_line["status"] == 503
    assert LEAK_MARKER not in json.dumps(lines)


def test_500_path_still_logs_unhandled_exception(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """Guards that non-connectivity errors keep their 'unhandled exception' log message."""
    caplog.set_level(logging.INFO)

    TestClient(app).get("/test-only/raise/undefined-table")

    messages = [record.getMessage() for record in caplog.records]
    assert "unhandled exception" in messages
    assert "database unavailable" not in messages
