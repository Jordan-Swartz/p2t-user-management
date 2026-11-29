"""
tests/integration/test_users_auth.py
------------------------------------

Role-based access against real PostgreSQL, with locally signed tokens
verified by the real verifier (test-only key resolution, tests/support/tokens.py):

  - TestClient: Viewer reads real records but its create/replace/delete get
    403 and leave the table unchanged; anonymous requests get 401 and change
    nothing
  - real HTTP: a test-only Uvicorn harness (a real server on a loopback port,
    built with create_app(key_resolver=...)) runs the whole protected CRUD and
    filter lifecycle over the network as Administrator, plus Viewer and
    anonymous denials. This is the protected-CRUD smoke the production image
    cannot run (it trusts only Auth0's keys); the harness lives in tests/ and
    never reaches the runtime image.
"""

import socket
import threading
import time
from collections.abc import Iterator

import httpx2
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from backend.main import create_app
from backend.settings import Settings
from tests.support.tokens import admin_token, bearer, make_test_key_resolver, viewer_token

pytestmark = pytest.mark.integration

AVERY = {"name": "Avery Brooks", "age": 31, "birth_state": "AZ"}
JORDAN = {"name": "Jordan Lee", "age": 45, "birth_state": "TX"}
# bound on harness start-up and on each HTTP request, so a hang fails the test
HARNESS_START_TIMEOUT_SECONDS = 10
HTTP_TIMEOUT_SECONDS = 5


def _rows(engine: Engine) -> list[tuple]:
    """helper: every users row, straight from the database."""
    with engine.connect() as connection:
        return list(connection.execute(text("SELECT id, name, age, birth_state FROM users")))


@pytest.fixture
def seeded(client: TestClient, engine: Engine) -> list[tuple]:
    """Two records created as Administrator; returns the table contents."""
    for record in (AVERY, JORDAN):
        assert client.post("/api/users", json=record).status_code == 201
    return _rows(engine)


# --- TestClient against the real database -----------------------------------------------


def test_viewer_reads_real_records(client: TestClient, seeded: list[tuple]) -> None:
    """Guards that a Viewer token can list, filter and retrieve stored records."""
    viewer = bearer(viewer_token())

    assert len(client.get("/api/users", headers=viewer).json()) == 2
    assert client.get("/api/users?birth_state=tx", headers=viewer).json() == [{"id": 2, **JORDAN}]
    assert client.get("/api/users/1", headers=viewer).json() == {"id": 1, **AVERY}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/users", {"name": "Not Stored", "age": 1, "birth_state": "VT"}),
        ("PUT", "/api/users/1", {"name": "Not Stored", "age": 1, "birth_state": "VT"}),
        ("DELETE", "/api/users/1", None),
    ],
    ids=["create", "replace", "delete"],
)
def test_viewer_writes_are_denied_and_change_nothing(
    client: TestClient, engine: Engine, seeded: list[tuple], method: str, path: str, body: dict
) -> None:
    """Guards that a Viewer's direct write/delete is 403 and the table is untouched."""
    response = client.request(method, path, json=body, headers=bearer(viewer_token()))

    assert response.status_code == 403
    assert _rows(engine) == seeded


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/users", AVERY),
        ("GET", "/api/users", None),
        ("GET", "/api/users?birth_state=AZ", None),
        ("GET", "/api/users/1", None),
        ("PUT", "/api/users/1", JORDAN),
        ("DELETE", "/api/users/1", None),
    ],
    ids=["create", "list", "filter", "get", "replace", "delete"],
)
def test_anonymous_requests_are_401_and_change_nothing(
    client: TestClient, engine: Engine, seeded: list[tuple], method: str, path: str, body: dict
) -> None:
    """Guards that without a token every operation is refused and the data is unchanged."""
    response = client.request(method, path, json=body, headers={"Authorization": ""})

    assert response.status_code == 401
    assert _rows(engine) == seeded


# --- real HTTP through a test-only Uvicorn harness -------------------------------------------


def _free_loopback_port() -> int:
    """helper: an unused TCP port on 127.0.0.1 for the harness server."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def harness_url(settings: Settings) -> Iterator[str]:
    """Run the app (test key resolver, test database) in a real Uvicorn server on loopback."""
    port = _free_loopback_port()
    app = create_app(settings, key_resolver=make_test_key_resolver())
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + HARNESS_START_TIMEOUT_SECONDS
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            pytest.fail("test harness server did not start", pytrace=False)
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        # graceful stop runs the lifespan, which disposes the engine
        server.should_exit = True
        thread.join(timeout=HARNESS_START_TIMEOUT_SECONDS)


def test_protected_crud_lifecycle_over_real_http(harness_url: str) -> None:
    """Guards the full protected CRUD/filter flow over real HTTP with role tokens."""
    admin, viewer = bearer(admin_token()), bearer(viewer_token())
    with httpx2.Client(base_url=harness_url, timeout=HTTP_TIMEOUT_SECONDS) as http:
        # public liveness, protected API
        assert http.get("/healthz").status_code == 200
        anonymous = http.get("/api/users")
        assert anonymous.status_code == 401
        assert anonymous.headers["WWW-Authenticate"] == "Bearer"

        # Administrator: create two, list, filter
        created = http.post("/api/users", json=AVERY, headers=admin)
        assert created.status_code == 201
        location = created.headers["Location"]
        assert created.json() == {"id": 1, **AVERY}
        assert http.post("/api/users", json=JORDAN, headers=admin).status_code == 201
        assert [u["id"] for u in http.get("/api/users", headers=admin).json()] == [1, 2]
        assert http.get("/api/users?birth_state=%20tx", headers=admin).json() == [
            {"id": 2, **JORDAN}
        ]

        # Viewer: reads succeed, writes and deletes are denied
        assert http.get(location, headers=viewer).json() == {"id": 1, **AVERY}
        assert http.post("/api/users", json=AVERY, headers=viewer).status_code == 403
        assert http.put(location, json=JORDAN, headers=viewer).status_code == 403
        assert http.delete(location, headers=viewer).status_code == 403

        # Administrator: replace keeps the ID, delete is 204 with no body, then 404s
        replaced = http.put(location, json=JORDAN, headers=admin)
        assert replaced.json() == {"id": 1, **JORDAN}
        assert http.get(location, headers=admin).json() == {"id": 1, **JORDAN}
        deleted = http.delete(location, headers=admin)
        assert (deleted.status_code, deleted.content) == (204, b"")
        assert http.get(location, headers=admin).status_code == 404
        assert http.put(location, json=AVERY, headers=admin).status_code == 404
        assert http.delete(location, headers=admin).status_code == 404
