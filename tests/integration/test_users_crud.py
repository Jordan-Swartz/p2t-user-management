"""
tests/integration/test_users_crud.py
------------------------------------

List, birth_state filter, PUT and DELETE against real PostgreSQL through the
FastAPI TestClient (POST/GET-by-ID basics live in test_users_api.py):

  - full lifecycle: create -> list -> filter -> replace -> read -> delete
  - ordering by ID, filter normalization, [] for no match, 422 for bad filters
  - PUT keeps the ID, is a strict full replacement and never creates records
  - DELETE returns an empty 204; GET/PUT/DELETE afterwards are 404
  - failed writes roll back and leave the session usable
  - a real database failure mid-request returns the generic 500, logs a
    sanitized, request-ID-correlated diagnostic, and later requests recover
  - an unreachable database returns the generic 503 on every users route
    (not 500), and connections the server dropped are replaced transparently
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.errors import UserNotFoundError
from backend.schemas import UserUpdate
from backend.services import user_service
from backend.settings import Settings
from tests.support.tokens import admin_client

pytestmark = pytest.mark.integration

AVERY = {"name": "Avery Brooks", "age": 31, "birth_state": "AZ"}
JORDAN = {"name": "Jordan Lee", "age": 45, "birth_state": "TX"}
RILEY = {"name": "Riley Chen", "age": 27, "birth_state": "AZ"}
# distinctive synthetic value; any appearance in a response or log line is a leak
LEAK_MARKER = "Zelda-Leak-Marker"


def _stored_rows(engine: Engine) -> list[dict[str, Any]]:
    """helper: read the users table directly, bypassing the API."""
    with engine.connect() as connection:
        result = connection.execute(
            text("SELECT id, name, age, birth_state FROM users ORDER BY id")
        )
        return [dict(row) for row in result.mappings()]


def _create(client: TestClient, payload: dict[str, Any]) -> dict[str, Any]:
    """helper: POST a user and return the created record."""
    response = client.post("/api/users", json=payload)
    assert response.status_code == 201
    return response.json()


# --- full lifecycle ------------------------------------------------------------------


def test_full_crud_lifecycle(client: TestClient, engine: Engine) -> None:
    """Guards the brief's end-to-end CRUD flow on one record against real storage."""
    created = _create(client, AVERY)
    user_url = f"/api/users/{created['id']}"

    assert client.get("/api/users").json() == [created]
    assert client.get(user_url).json() == created

    replaced = client.put(user_url, json={"name": "Avery Lee", "age": 32, "birth_state": "CO"})
    assert replaced.status_code == 200
    assert replaced.json() == {
        "id": created["id"],
        "name": "Avery Lee",
        "age": 32,
        "birth_state": "CO",
    }
    assert client.get(user_url).json() == replaced.json()
    assert _stored_rows(engine) == [replaced.json()]

    deleted = client.delete(user_url)
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert client.get(user_url).status_code == 404
    assert client.get("/api/users").json() == []
    assert _stored_rows(engine) == []


# --- list and filter -----------------------------------------------------------------


def test_list_is_empty_array_when_no_users(client: TestClient) -> None:
    """Guards that an empty table lists as [] rather than 404 or null."""
    response = client.get("/api/users")

    assert response.status_code == 200
    assert response.json() == []


def test_list_returns_all_users_ordered_by_id(client: TestClient) -> None:
    """Guards deterministic ordering: records come back by ascending ID."""
    created = [_create(client, payload) for payload in (AVERY, JORDAN, RILEY)]

    listed = client.get("/api/users").json()

    assert listed == created
    assert [user["id"] for user in listed] == sorted(user["id"] for user in listed)


def test_list_order_follows_id_not_update_time(client: TestClient) -> None:
    """Guards that updating a record does not move it in the list (ORDER BY id, not heap order)."""
    first, second = _create(client, AVERY), _create(client, JORDAN)
    client.put(f"/api/users/{first['id']}", json={**AVERY, "age": 50})

    assert [user["id"] for user in client.get("/api/users").json()] == [first["id"], second["id"]]


def test_filter_selects_only_matching_state(client: TestClient) -> None:
    """Guards the brief's state filter across records in two states."""
    avery, jordan, riley = (_create(client, payload) for payload in (AVERY, JORDAN, RILEY))

    assert client.get("/api/users", params={"birth_state": "AZ"}).json() == [avery, riley]
    assert client.get("/api/users", params={"birth_state": "TX"}).json() == [jordan]


def test_filter_is_normalized_like_the_body(client: TestClient) -> None:
    """Guards that ' az ' filters the same as 'AZ', matching stored upper-case codes."""
    avery = _create(client, {**AVERY, "birth_state": "az"})

    response = client.get("/api/users", params={"birth_state": " az "})

    assert response.status_code == 200
    assert response.json() == [avery]


def test_filter_with_valid_unmatched_state_returns_empty_array(client: TestClient) -> None:
    """Guards that a real state with no users is [] and not an error."""
    _create(client, AVERY)

    response = client.get("/api/users", params={"birth_state": "WY"})

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("bad_state", ["", "ZZ", "DC", "PR", "Texas"])
def test_invalid_filter_returns_422(client: TestClient, bad_state: str) -> None:
    """Guards that non-state filter values are a documented client error."""
    _create(client, AVERY)

    response = client.get("/api/users", params={"birth_state": bad_state})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "birth_state"]


# --- PUT -----------------------------------------------------------------------------


def test_put_keeps_id_and_normalizes_input(client: TestClient, engine: Engine) -> None:
    """Guards that PUT stores trimmed/upper-cased values under the same ID."""
    created = _create(client, AVERY)

    response = client.put(
        f"/api/users/{created['id']}", json={"name": "  Avery Lee ", "age": 0, "birth_state": " nm"}
    )

    expected = {"id": created["id"], "name": "Avery Lee", "age": 0, "birth_state": "NM"}
    assert response.status_code == 200
    assert response.json() == expected
    assert _stored_rows(engine) == [expected]


def test_put_changes_only_the_target_record(client: TestClient, engine: Engine) -> None:
    """Guards that the UPDATE is scoped to one primary key."""
    avery, jordan = _create(client, AVERY), _create(client, JORDAN)

    client.put(f"/api/users/{avery['id']}", json=RILEY)

    assert _stored_rows(engine) == [{"id": avery["id"], **RILEY}, jordan]


def test_put_missing_user_returns_404_and_creates_nothing(
    client: TestClient, engine: Engine
) -> None:
    """Guards that PUT is not an upsert: an unknown ID stays unknown."""
    response = client.put("/api/users/42", json=AVERY)

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}
    assert _stored_rows(engine) == []


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Avery Lee"},
        {**AVERY, "id": 7},
        {**AVERY, "name": "  "},
        {**AVERY, "age": -1},
        {**AVERY, "age": "32"},
        {**AVERY, "age": 32.0},
        {**AVERY, "birth_state": "XX"},
    ],
    ids=[
        "partial",
        "id-in-body",
        "blank-name",
        "age-negative",
        "age-string",
        "age-float",
        "bad-state",
    ],
)
def test_put_invalid_body_is_rejected_and_record_unchanged(
    client: TestClient, engine: Engine, payload: dict[str, Any]
) -> None:
    """Guards that an invalid replacement is 422 and leaves the stored row intact."""
    created = _create(client, AVERY)

    response = client.put(f"/api/users/{created['id']}", json=payload)

    assert response.status_code == 422
    assert _stored_rows(engine) == [created]


def test_put_malformed_json_is_rejected(client: TestClient, engine: Engine) -> None:
    """Guards that broken JSON on PUT is a 422 and changes nothing."""
    created = _create(client, AVERY)

    response = client.put(
        f"/api/users/{created['id']}",
        content='{"name": "Avery", "age": ',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert _stored_rows(engine) == [created]


@pytest.mark.parametrize("bad_id", ["0", "-3", "abc", "99999999999"])
def test_put_and_delete_invalid_id_return_422(client: TestClient, bad_id: str) -> None:
    """Guards that PUT and DELETE reject malformed or out-of-range IDs before any query."""
    assert client.put(f"/api/users/{bad_id}", json=AVERY).status_code == 422
    assert client.delete(f"/api/users/{bad_id}").status_code == 422


# --- DELETE --------------------------------------------------------------------------


def test_delete_then_get_put_and_repeat_delete_are_404(client: TestClient) -> None:
    """Guards the brief's nonexistent-record cases after a delete, including repeated DELETE."""
    created = _create(client, AVERY)
    user_url = f"/api/users/{created['id']}"

    assert client.delete(user_url).status_code == 204

    for response in (
        client.get(user_url),
        client.put(user_url, json=JORDAN),
        client.delete(user_url),
    ):
        assert response.status_code == 404
        assert response.json() == {"detail": "User not found"}


def test_delete_removes_only_the_target_record(client: TestClient, engine: Engine) -> None:
    """Guards that the DELETE is scoped to one primary key."""
    avery, jordan = _create(client, AVERY), _create(client, JORDAN)

    client.delete(f"/api/users/{avery['id']}")

    assert _stored_rows(engine) == [jordan]


def test_deleted_ids_are_not_reused(client: TestClient) -> None:
    """Guards that a new record never takes over a deleted record's ID."""
    deleted = _create(client, AVERY)
    client.delete(f"/api/users/{deleted['id']}")

    created = _create(client, JORDAN)

    assert created["id"] > deleted["id"]


# --- transactions, failures and cleanup ----------------------------------------------


def test_failed_replace_rolls_back_and_session_stays_usable(
    client: TestClient, engine: Engine
) -> None:
    """Guards replace_user's rollback: a rejected UPDATE leaves the row and the session intact."""
    created = _create(client, AVERY)
    # model_construct skips validation, so the database CHECK is what rejects it
    invalid = UserUpdate.model_construct(name="Avery", age=500, birth_state="AZ")

    with Session(engine, expire_on_commit=False) as session:
        with pytest.raises(IntegrityError):
            user_service.replace_user(session, created["id"], invalid)
        replaced = user_service.replace_user(
            session, created["id"], UserUpdate.model_validate(JORDAN)
        )

    assert replaced.id == created["id"]
    assert _stored_rows(engine) == [{"id": created["id"], **JORDAN}]


def test_not_found_write_leaves_session_usable(engine: Engine) -> None:
    """Guards that the 404 path of replace/delete ends its transaction cleanly."""
    with Session(engine, expire_on_commit=False) as session:
        for operation in (
            lambda: user_service.replace_user(session, 999, UserUpdate.model_validate(AVERY)),
            lambda: user_service.delete_user(session, 999),
        ):
            with pytest.raises(UserNotFoundError):
                operation()
            assert not session.in_transaction()
        assert user_service.list_users(session) == []


@contextmanager
def _users_table_offline(engine: Engine) -> Iterator[None]:
    """helper: rename the users table away so queries fail for real, then always restore it."""
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE users RENAME TO users_offline"))
    try:
        yield
    finally:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE users_offline RENAME TO users"))


def test_database_failure_returns_generic_500_with_correlated_safe_log(
    capsys: pytest.CaptureFixture[str], settings: Settings, engine: Engine
) -> None:
    """Guards that a real DB error is a generic 500 with a sanitized, request-ID-matched log."""
    # build the app inside the test so its JSON handler writes to the captured stdout
    with (
        admin_client(settings) as client,
        _users_table_offline(engine),
    ):
        capsys.readouterr()

        response = client.put(
            "/api/users/1", json={"name": LEAK_MARKER, "age": 31, "birth_state": "AZ"}
        )

        output = capsys.readouterr().out
        checked_out = client.app.state.engine.pool.checkedout()

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert LEAK_MARKER not in response.text
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    lines = [line for line in lines if line["logger"].startswith("backend.")]
    [error] = [line for line in lines if line["message"] == "unhandled exception"]
    [request_line] = [line for line in lines if line["message"] == "request completed"]
    request_id = response.headers["X-Request-ID"]
    assert error["request_id"] == request_id == request_line["request_id"]
    assert error["exception_type"] == "sqlalchemy.exc.ProgrammingError"
    assert "psycopg.errors.UndefinedTable" in error["exception_causes"]
    assert any(frame.startswith("backend/services/user_service.py") for frame in error["frames"])
    assert (request_line["route"], request_line["status"]) == ("/api/users/{user_id}", 500)
    # no submitted values, SQL text or credentials anywhere in the app's log lines
    app_output = json.dumps(lines)
    assert LEAK_MARKER not in app_output
    assert "UPDATE users" not in app_output
    assert "p2t-test-only" not in app_output
    assert checked_out == 0


def test_requests_recover_after_database_failure(client: TestClient, engine: Engine) -> None:
    """Guards that a failed request leaves no broken connection behind for later requests."""
    with _users_table_offline(engine):
        assert client.get("/api/users").status_code == 500
        assert client.delete("/api/users/1").status_code == 500

    created = _create(client, AVERY)
    assert client.get("/api/users").json() == [created]
    assert client.app.state.engine.pool.checkedout() == 0


def test_crud_requests_return_their_connections_to_the_pool(client: TestClient) -> None:
    """Guards the session lifecycle across every new route, including error paths."""
    created = _create(client, AVERY)
    user_url = f"/api/users/{created['id']}"
    client.get("/api/users")
    client.get("/api/users", params={"birth_state": "ZZ"})
    client.put(user_url, json=JORDAN)
    client.put("/api/users/999", json=JORDAN)
    client.delete(user_url)
    client.delete(user_url)

    assert client.app.state.engine.pool.checkedout() == 0


# --- database unavailable: 503 ---------------------------------------------------------

# port 1 on the test database host: the host exists but nothing listens there,
# so every connection attempt is refused immediately
UNREACHABLE_PORT = 1


def _unreachable_settings(settings: Settings) -> Settings:
    """helper: the test settings, but pointing at a port where no database listens."""
    url = make_url(settings.database_url.get_secret_value()).set(port=UNREACHABLE_PORT)
    return Settings(_env_file=None, database_url=url.render_as_string(hide_password=False))


def test_unreachable_database_returns_503_on_every_users_route(settings: Settings) -> None:
    """Guards that a real connection failure is a generic 503 on every route; healthz stays up."""
    requests = [
        ("POST", "/api/users", AVERY),
        ("GET", "/api/users", None),
        ("GET", "/api/users/1", None),
        ("PUT", "/api/users/1", AVERY),
        ("DELETE", "/api/users/1", None),
    ]
    with admin_client(_unreachable_settings(settings)) as client:
        for method, path, body in requests:
            response = client.request(method, path, json=body)
            assert (method, path, response.status_code) == (method, path, 503)
            assert response.json() == {"detail": "Service temporarily unavailable"}
        assert client.get("/readyz").status_code == 503
        assert client.get("/healthz").status_code == 200
        assert client.app.state.engine.pool.checkedout() == 0


def test_unreachable_database_log_is_sanitized_and_correlated(
    capsys: pytest.CaptureFixture[str], settings: Settings
) -> None:
    """Guards that the 503 log line names the driver failure but no values or credentials."""
    # build the app inside the test so its JSON handler writes to the captured stdout
    with admin_client(_unreachable_settings(settings)) as client:
        capsys.readouterr()
        response = client.put("/api/users/1", json={**AVERY, "name": LEAK_MARKER})
        output = capsys.readouterr().out

    assert response.status_code == 503
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    lines = [line for line in lines if line["logger"].startswith("backend.")]
    [error] = [line for line in lines if line["message"] == "database unavailable"]
    [request_line] = [line for line in lines if line["message"] == "request completed"]
    assert error["request_id"] == response.headers["X-Request-ID"] == request_line["request_id"]
    assert error["exception_type"] == "sqlalchemy.exc.OperationalError"
    assert "psycopg.OperationalError" in error["exception_causes"]
    assert any(frame.startswith("backend/services/user_service.py") for frame in error["frames"])
    assert request_line["status"] == 503
    app_output = json.dumps(lines)
    assert LEAK_MARKER not in app_output
    assert "p2t-test-only" not in app_output
    assert "unhandled exception" not in app_output


def test_connections_dropped_by_the_server_are_replaced(client: TestClient, engine: Engine) -> None:
    """Guards that a server-side disconnect between requests is neither a 500 nor a 503."""
    created = _create(client, AVERY)
    # end every other session on the test database, as a database restart would
    with engine.connect() as connection:
        connection.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
        )

    response = client.get(f"/api/users/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created
