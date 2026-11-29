"""
tests/unit/test_api_errors.py
-----------------------------

HTTP error contract and request context, with the database replaced by a
stub session (real PostgreSQL behaviour is covered in tests/integration/):

  - 422 bodies carry field locations but never the submitted values
  - 404 for a missing user, 422 for invalid IDs
  - unexpected exceptions return a generic 500 and log only sanitized details
  - every response has a server-generated X-Request-ID that also appears in
    the request's log line, together with the route template
"""

import json
import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.db import get_session
from backend.main import create_app
from backend.settings import Settings
from tests.support.tokens import admin_token, bearer, make_test_key_resolver

# distinctive synthetic value; any appearance in a response or log line is a leak
LEAK_MARKER = "Zelda-Leak-Marker"


class _EmptySession:
    """Stub session whose lookups always miss, for 404 paths without a database."""

    def get(self, _model: object, _ident: object) -> None:
        """helper: behave like Session.get for an ID that does not exist."""
        return None


def _stub_session() -> Iterator[_EmptySession]:
    """helper: replace the real per-request session dependency."""
    yield _EmptySession()


@pytest.fixture
def app() -> FastAPI:
    """App built from defaults, with a failing test route and a stub session."""
    application = create_app(Settings(_env_file=None), key_resolver=make_test_key_resolver())

    @application.get("/test-only/boom/{item_id}")
    def boom(item_id: int) -> None:
        """helper: simulate an unexpected failure whose message holds a value."""
        raise RuntimeError(f"failed for {LEAK_MARKER} item {item_id}")

    application.dependency_overrides[get_session] = _stub_session
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """Test client for the app above."""
    return TestClient(app, headers=bearer(admin_token()))


def _request_logs(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """helper: the 'request completed' records captured so far."""
    return [record for record in caplog.records if record.getMessage() == "request completed"]


# --- 422 validation --------------------------------------------------------------


def test_invalid_body_returns_locations_without_values(client: TestClient) -> None:
    """Guards that 422 bodies point at fields but never echo what was sent."""
    response = client.post(
        "/api/users", json={"name": LEAK_MARKER, "age": "thirty", "birth_state": "XX"}
    )

    assert response.status_code == 422
    issues = response.json()["detail"]
    assert {tuple(issue["loc"]) for issue in issues} == {("body", "age"), ("body", "birth_state")}
    assert all(set(issue) == {"loc", "msg", "type"} for issue in issues)
    assert LEAK_MARKER not in response.text
    assert "thirty" not in response.text


def test_malformed_json_returns_422(client: TestClient) -> None:
    """Guards that unparseable JSON is a client error, not a crash, and is not echoed."""
    response = client.post(
        "/api/users",
        content=f'{{"name": "{LEAK_MARKER}", "age": ',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "json_invalid"
    assert LEAK_MARKER not in response.text


def test_unknown_field_returns_422(client: TestClient) -> None:
    """Guards that a client-supplied id is rejected rather than ignored."""
    response = client.post(
        "/api/users", json={"id": 9, "name": "Avery", "age": 31, "birth_state": "AZ"}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "id"]


@pytest.mark.parametrize("bad_id", ["0", "-1", "abc", "1.5", "2147483648"])
def test_invalid_user_id_returns_422(client: TestClient, bad_id: str) -> None:
    """Guards that only positive IDs within the database's integer range are accepted."""
    response = client.get(f"/api/users/{bad_id}")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "user_id"]


# --- 404 -------------------------------------------------------------------------


def test_missing_user_returns_404(client: TestClient) -> None:
    """Guards the not-found contract for a valid but unused ID."""
    response = client.get("/api/users/12345")

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


# --- 500 and logging ---------------------------------------------------------------


def test_unexpected_exception_returns_generic_500(client: TestClient) -> None:
    """Guards that internal failures never leak messages or traces to the client."""
    response = client.get("/test-only/boom/7")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert response.headers["X-Request-ID"]
    assert LEAK_MARKER not in response.text


def test_unexpected_exception_is_logged_without_its_message(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Guards that the error log has type and code location, but not the leaking message."""
    caplog.set_level(logging.INFO)

    response = client.get("/test-only/boom/7")

    [error] = [record for record in caplog.records if record.getMessage() == "unhandled exception"]
    assert error.fields["exception_type"] == "builtins.RuntimeError"
    assert any("in boom" in frame for frame in error.fields["frames"])
    assert LEAK_MARKER not in caplog.text
    assert LEAK_MARKER not in str(error.fields)
    [request_log] = _request_logs(caplog)
    assert request_log.fields["status"] == 500
    assert response.headers["X-Request-ID"]


def test_every_response_gets_a_fresh_server_generated_request_id(client: TestClient) -> None:
    """Guards that request IDs are unique and a client cannot choose its own."""
    first = client.get("/healthz", headers={"X-Request-ID": "client-chosen"})
    second = client.get("/healthz")

    assert first.headers["X-Request-ID"] != "client-chosen"
    assert len(first.headers["X-Request-ID"]) == 32
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]


def test_request_log_uses_route_template_and_matches_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Guards that JSON log lines correlate with the response and omit raw paths and queries."""
    # build the app inside the test so its JSON handler writes to the captured stdout
    application = create_app(Settings(_env_file=None), key_resolver=make_test_key_resolver())
    application.dependency_overrides[get_session] = _stub_session
    client = TestClient(application, headers=bearer(admin_token()))
    capsys.readouterr()

    response = client.get("/api/users/12345?note=" + LEAK_MARKER)

    output = capsys.readouterr().out
    # only the app's own JSON lines (the test client's httpx2 logger also prints the URL)
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    lines = [line for line in lines if line["logger"].startswith("backend.")]
    app_output = json.dumps(lines)
    [request_line] = [line for line in lines if line["message"] == "request completed"]
    assert request_line["request_id"] == response.headers["X-Request-ID"]
    assert request_line["method"] == "GET"
    assert request_line["route"] == "/api/users/{user_id}"
    assert request_line["status"] == response.status_code
    assert isinstance(request_line["duration_ms"], float)
    assert response.status_code == 404
    assert "12345" not in app_output
    assert LEAK_MARKER not in app_output


# --- OpenAPI -----------------------------------------------------------------------


def test_openapi_documents_user_routes_and_error_bodies(client: TestClient) -> None:
    """Guards that the generated docs list the real routes, status codes and safe 422 shape."""
    spec = client.get("/openapi.json").json()

    post = spec["paths"]["/api/users"]["post"]
    get = spec["paths"]["/api/users/{user_id}"]["get"]
    assert set(post["responses"]) == {"201", "401", "403", "422", "500", "503"}
    assert set(get["responses"]) == {"200", "401", "403", "404", "422", "500", "503"}
    issue = spec["components"]["schemas"]["ValidationIssue"]
    assert set(issue["properties"]) == {"loc", "msg", "type"}
