"""
tests/unit/test_users_routes.py
-------------------------------

HTTP wiring of the list, filter, PUT and DELETE routes, with the user service
replaced by in-memory fakes (real PostgreSQL behaviour is covered in
tests/integration/):

  - list returns the service's records; the birth_state filter is trimmed and
    upper-cased before it reaches the service, and invalid values are 422
  - PUT passes the validated body through and returns the record; 404/422
  - DELETE returns 204 with an empty body; a missing ID is 404
  - OpenAPI documents every users route with its real status codes
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.db import get_session
from backend.errors import UserNotFoundError
from backend.main import create_app
from backend.models import User
from backend.schemas import UserUpdate
from backend.services import user_service
from backend.settings import Settings
from tests.support.tokens import admin_token, bearer, make_test_key_resolver

AVERY = {"name": "Avery Brooks", "age": 31, "birth_state": "AZ"}
# distinctive synthetic value; any appearance in a response is a leak
LEAK_MARKER = "Zelda-Leak-Marker"


def _no_session() -> Iterator[None]:
    """helper: stand in for the real session dependency; the fakes never use it."""
    yield None


class FakeUserService:
    """In-memory replacement for user_service that records what the routes passed in."""

    def __init__(self) -> None:
        """Start with one stored user (ID 1) and no recorded calls."""
        self.users = {1: User(id=1, **AVERY)}
        self.calls: list[tuple[str, Any]] = []

    def list_users(self, _session: object, birth_state: str | None = None) -> list[User]:
        """helper: fake list_users, filtering the in-memory users by state."""
        self.calls.append(("list", birth_state))
        return [u for u in self.users.values() if birth_state in (None, u.birth_state)]

    def replace_user(self, _session: object, user_id: int, data: UserUpdate) -> User:
        """helper: fake replace_user, raising UserNotFoundError for unknown IDs."""
        self.calls.append(("replace", (user_id, data)))
        if user_id not in self.users:
            raise UserNotFoundError(user_id)
        self.users[user_id] = User(id=user_id, **data.model_dump())
        return self.users[user_id]

    def delete_user(self, _session: object, user_id: int) -> None:
        """helper: fake delete_user, raising UserNotFoundError for unknown IDs."""
        self.calls.append(("delete", user_id))
        if self.users.pop(user_id, None) is None:
            raise UserNotFoundError(user_id)


@pytest.fixture
def fake_service(monkeypatch: pytest.MonkeyPatch) -> FakeUserService:
    """Swap the service functions the routes call for the in-memory fake."""
    fake = FakeUserService()
    for name in ("list_users", "replace_user", "delete_user"):
        monkeypatch.setattr(user_service, name, getattr(fake, name))
    return fake


@pytest.fixture
def app(fake_service: FakeUserService) -> FastAPI:
    """App built from defaults, with no database session."""
    application = create_app(Settings(_env_file=None), key_resolver=make_test_key_resolver())
    application.dependency_overrides[get_session] = _no_session
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """Test client for the app above."""
    return TestClient(app, headers=bearer(admin_token()))


# --- list and filter --------------------------------------------------------------


def test_list_returns_records_as_array(client: TestClient) -> None:
    """Guards the list contract: 200 and a JSON array of full records."""
    response = client.get("/api/users")

    assert response.status_code == 200
    assert response.json() == [{"id": 1, **AVERY}]


def test_list_without_filter_passes_none(client: TestClient, fake_service: FakeUserService) -> None:
    """Guards that an absent filter means 'all users', not an empty state code."""
    client.get("/api/users")

    assert fake_service.calls == [("list", None)]


def test_filter_is_trimmed_and_upper_cased(
    client: TestClient, fake_service: FakeUserService
) -> None:
    """Guards that ?birth_state= uses the same normalization as the body field."""
    response = client.get("/api/users", params={"birth_state": " az "})

    assert response.status_code == 200
    assert fake_service.calls == [("list", "AZ")]
    assert response.json() == [{"id": 1, **AVERY}]


def test_filter_with_no_match_returns_empty_array(client: TestClient) -> None:
    """Guards that a valid but unmatched state is [] rather than 404."""
    response = client.get("/api/users", params={"birth_state": "TX"})

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("bad_state", ["", "ZZ", "DC", "Arizona", LEAK_MARKER])
def test_invalid_filter_returns_422_without_echo(
    client: TestClient, fake_service: FakeUserService, bad_state: str
) -> None:
    """Guards that bad filter values are rejected before the service and never echoed."""
    response = client.get("/api/users", params={"birth_state": bad_state})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "birth_state"]
    assert LEAK_MARKER not in response.text
    assert fake_service.calls == []


# --- PUT --------------------------------------------------------------------------


def test_put_replaces_and_returns_record_with_same_id(
    client: TestClient, fake_service: FakeUserService
) -> None:
    """Guards the PUT contract: 200, normalized body passed through, ID unchanged."""
    response = client.put(
        "/api/users/1", json={"name": " Avery Lee ", "age": 32, "birth_state": "co"}
    )

    assert response.status_code == 200
    assert response.json() == {"id": 1, "name": "Avery Lee", "age": 32, "birth_state": "CO"}
    [(operation, (user_id, data))] = fake_service.calls
    assert (operation, user_id) == ("replace", 1)
    assert data.model_dump() == {"name": "Avery Lee", "age": 32, "birth_state": "CO"}


def test_put_missing_user_returns_404(client: TestClient) -> None:
    """Guards that PUT never creates a record for an unknown ID (no upsert)."""
    response = client.put("/api/users/99", json=AVERY)

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Avery Brooks", "age": 31},
        {**AVERY, "id": 2},
        {**AVERY, "age": True},
        {**AVERY, "name": ""},
        {**AVERY, "birth_state": "XX"},
    ],
    ids=["partial", "id-in-body", "age-bool", "empty-name", "bad-state"],
)
def test_put_invalid_body_returns_422_and_skips_service(
    client: TestClient, fake_service: FakeUserService, payload: dict[str, Any]
) -> None:
    """Guards that PUT is a strict full replacement: partial or invalid bodies are 422."""
    response = client.put("/api/users/1", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "body"
    assert fake_service.calls == []


@pytest.mark.parametrize("bad_id", ["0", "-1", "abc", "2147483648"])
def test_put_invalid_id_returns_422(client: TestClient, bad_id: str) -> None:
    """Guards that PUT validates the path ID like GET does."""
    response = client.put(f"/api/users/{bad_id}", json=AVERY)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "user_id"]


# --- DELETE -----------------------------------------------------------------------


def test_delete_returns_204_with_empty_body(
    client: TestClient, fake_service: FakeUserService
) -> None:
    """Guards the DELETE contract: 204 and no body at all."""
    response = client.delete("/api/users/1")

    assert response.status_code == 204
    assert response.content == b""
    assert fake_service.calls == [("delete", 1)]


def test_repeated_delete_returns_404(client: TestClient) -> None:
    """Guards that deleting an already-deleted record is a 404, not a silent 204."""
    client.delete("/api/users/1")

    response = client.delete("/api/users/1")

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


@pytest.mark.parametrize("bad_id", ["0", "abc", "2147483648"])
def test_delete_invalid_id_returns_422(client: TestClient, bad_id: str) -> None:
    """Guards that DELETE validates the path ID before touching the service."""
    response = client.delete(f"/api/users/{bad_id}")

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "user_id"]


# --- OpenAPI ----------------------------------------------------------------------


def test_openapi_documents_every_users_route(client: TestClient) -> None:
    """Guards that the generated docs match the real routes and status codes."""
    paths = client.get("/openapi.json").json()["paths"]

    collection = paths["/api/users"]
    item = paths["/api/users/{user_id}"]
    assert set(collection) == {"get", "post"}
    assert set(item) == {"get", "put", "delete"}
    assert set(collection["get"]["responses"]) == {"200", "401", "403", "422", "500", "503"}
    assert set(item["put"]["responses"]) == {"200", "401", "403", "404", "422", "500", "503"}
    assert set(item["delete"]["responses"]) == {"204", "401", "403", "404", "422", "500", "503"}
    [parameter] = collection["get"]["parameters"]
    assert (parameter["name"], parameter["in"], parameter["required"]) == (
        "birth_state",
        "query",
        False,
    )
