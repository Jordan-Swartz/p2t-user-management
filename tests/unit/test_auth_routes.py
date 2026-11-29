"""
tests/unit/test_auth_routes.py
------------------------------

Role-based access on every /api/users route, through the real verifier and
locally signed tokens, with the user service and session faked (real
PostgreSQL behaviour with tokens is in tests/integration/):

  - no token, a non-Bearer scheme or an invalid token -> 401 + WWW-Authenticate,
    on all six operations, before the session or service is touched
  - Viewer reads (list, filter, by ID) and gets 403 on create/replace/delete
  - Administrator can do everything; each permission unlocks only its routes
  - signing keys unavailable -> generic 503, never authorized
  - health, readiness and docs stay public; OpenAPI declares bearer security
  - tokens never appear in logs
"""

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.auth import DELETE_USERS, READ_USERS, WRITE_USERS
from backend.db import get_session
from backend.errors import SigningKeysUnavailableError
from backend.main import create_app
from backend.models import User
from backend.services import user_service
from backend.settings import Settings
from tests.support.tokens import (
    access_claims,
    admin_token,
    bearer,
    make_test_key_resolver,
    shared_signing_key,
    viewer_token,
)

AVERY = {"name": "Avery Brooks", "age": 31, "birth_state": "AZ"}

# (method, path, JSON body, permission it needs, success status)
OPERATIONS = [
    ("POST", "/api/users", AVERY, WRITE_USERS, 201),
    ("GET", "/api/users", None, READ_USERS, 200),
    ("GET", "/api/users?birth_state=az", None, READ_USERS, 200),
    ("GET", "/api/users/1", None, READ_USERS, 200),
    ("PUT", "/api/users/1", AVERY, WRITE_USERS, 200),
    ("DELETE", "/api/users/1", None, DELETE_USERS, 204),
]
OPERATION_IDS = ["create", "list", "filter", "get", "replace", "delete"]
READ_OPERATIONS = [op for op in OPERATIONS if op[3] == READ_USERS]
MUTATING_OPERATIONS = [op for op in OPERATIONS if op[3] != READ_USERS]


class Recorder:
    """Counts session openings and service calls, so tests can prove nothing ran."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.sessions = 0
        self.service_calls: list[str] = []


@pytest.fixture
def recorder() -> Recorder:
    """A fresh recorder per test."""
    return Recorder()


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, recorder: Recorder) -> FastAPI:
    """App with the test key resolver, a counting fake session and a fake service."""
    application = create_app(Settings(_env_file=None), key_resolver=make_test_key_resolver())

    def counting_session() -> Iterator[None]:
        """helper: stand-in session dependency that records each opening."""
        recorder.sessions += 1
        yield None

    def fake(name: str, result: Any) -> Any:
        """helper: build a fake service function that records its call."""

        def call(*_args: Any) -> Any:
            """helper: record the call and return the canned result."""
            recorder.service_calls.append(name)
            return result

        return call

    user = User(id=1, **AVERY)
    monkeypatch.setattr(user_service, "create_user", fake("create", user))
    monkeypatch.setattr(user_service, "list_users", fake("list", [user]))
    monkeypatch.setattr(user_service, "get_user", fake("get", user))
    monkeypatch.setattr(user_service, "replace_user", fake("replace", user))
    monkeypatch.setattr(user_service, "delete_user", fake("delete", None))
    application.dependency_overrides[get_session] = counting_session
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """Client that sends no Authorization header unless a test adds one."""
    return TestClient(app)


def _send(client: TestClient, operation: tuple, headers: dict[str, str] | None = None) -> Any:
    """helper: perform one entry of OPERATIONS with optional headers."""
    method, path, body, _permission, _status = operation
    return client.request(method, path, json=body, headers=headers or {})


def _token_with(*permissions: str) -> str:
    """helper: valid token carrying exactly the given permissions."""
    return shared_signing_key().sign(access_claims(list(permissions)))


# --- 401: no usable token ---------------------------------------------------------------


@pytest.mark.parametrize("operation", OPERATIONS, ids=OPERATION_IDS)
def test_missing_token_is_401_before_any_work(
    client: TestClient, recorder: Recorder, operation: tuple
) -> None:
    """Guards that every route requires a token and refuses before opening a session."""
    response = _send(client, operation)

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert recorder.sessions == 0
    assert recorder.service_calls == []


@pytest.mark.parametrize(
    "authorization",
    ["Basic dXNlcjpwYXNz", "Bearer", "bearer", "Token abc"],
    ids=["basic", "bearer-without-token", "lowercase-without-token", "other-scheme"],
)
def test_non_bearer_authorization_is_401(client: TestClient, authorization: str) -> None:
    """Guards that only `Bearer <token>` is accepted as credentials."""
    response = client.get("/api/users", headers={"Authorization": authorization})

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.parametrize("operation", OPERATIONS, ids=OPERATION_IDS)
@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        shared_signing_key().sign(access_claims(["read:users", "write:users"], lifetime=-3600)),
        shared_signing_key().sign(access_claims(["read:users"], aud="https://other-api")),
    ],
    ids=["garbage", "expired", "wrong-audience"],
)
def test_invalid_token_is_401_before_any_work(
    client: TestClient, recorder: Recorder, operation: tuple, token: str
) -> None:
    """Guards per-operation 401 for tokens that fail verification."""
    response = _send(client, operation, bearer(token))

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid access token"}
    assert response.headers["WWW-Authenticate"] == 'Bearer error="invalid_token"'
    assert recorder.sessions == 0
    assert recorder.service_calls == []


def test_missing_token_wins_over_invalid_body(client: TestClient) -> None:
    """Guards that an anonymous caller learns nothing about body validation (401, not 422)."""
    response = client.post("/api/users", json={"name": "", "age": "x", "birth_state": "ZZ"})

    assert response.status_code == 401


# --- 403 and success by role -----------------------------------------------------------------


@pytest.mark.parametrize("operation", READ_OPERATIONS, ids=["list", "filter", "get"])
def test_viewer_can_read(client: TestClient, operation: tuple) -> None:
    """Guards that the Viewer role (read:users) can list, filter and retrieve."""
    response = _send(client, operation, bearer(viewer_token()))

    assert response.status_code == operation[4]


@pytest.mark.parametrize("operation", MUTATING_OPERATIONS, ids=["create", "replace", "delete"])
def test_viewer_cannot_write_or_delete(
    client: TestClient, recorder: Recorder, operation: tuple
) -> None:
    """Guards direct API denial for the Viewer: 403, and the service is never called."""
    response = _send(client, operation, bearer(viewer_token()))

    assert response.status_code == 403
    assert response.json() == {"detail": "Insufficient permissions"}
    assert response.headers["WWW-Authenticate"] == 'Bearer error="insufficient_scope"'
    assert recorder.sessions == 0
    assert recorder.service_calls == []


@pytest.mark.parametrize("operation", OPERATIONS, ids=OPERATION_IDS)
def test_administrator_can_do_everything(client: TestClient, operation: tuple) -> None:
    """Guards that the Administrator role reaches every operation."""
    response = _send(client, operation, bearer(admin_token()))

    assert response.status_code == operation[4]


@pytest.mark.parametrize("operation", OPERATIONS, ids=OPERATION_IDS)
def test_each_permission_unlocks_only_its_routes(client: TestClient, operation: tuple) -> None:
    """Guards that the permission mapping is exact: one permission never implies another."""
    for permission in (READ_USERS, WRITE_USERS, DELETE_USERS):
        response = _send(client, operation, bearer(_token_with(permission)))

        expected = operation[4] if permission == operation[3] else 403
        assert response.status_code == expected, permission


@pytest.mark.parametrize("operation", OPERATIONS, ids=OPERATION_IDS)
def test_token_without_permissions_claim_is_403(client: TestClient, operation: tuple) -> None:
    """Guards fail-closed RBAC: a valid token with no permissions claim gets nothing."""
    token = shared_signing_key().sign(access_claims(None))

    assert _send(client, operation, bearer(token)).status_code == 403


# --- 503: keys unavailable -----------------------------------------------------------------------


def test_unavailable_signing_keys_give_generic_503(
    recorder: Recorder, caplog: pytest.LogCaptureFixture
) -> None:
    """Guards the approved outage contract: 503, generic body, never authorized."""

    class DownResolver:
        """helper: key source that is unreachable."""

        def get_signing_key(self, kid: str) -> Any:
            """helper: always report the outage."""
            raise SigningKeysUnavailableError("down")

    application = create_app(Settings(_env_file=None), key_resolver=DownResolver())
    client = TestClient(application)

    with caplog.at_level(logging.INFO):
        response = client.get("/api/users", headers=bearer(admin_token()))

    assert response.status_code == 503
    assert response.json() == {"detail": "Service temporarily unavailable"}
    assert "auth signing keys unavailable" in caplog.text


# --- public routes, OpenAPI and logs ------------------------------------------------------------


@pytest.mark.parametrize("path", ["/healthz", "/docs", "/openapi.json"])
def test_public_routes_need_no_token(client: TestClient, path: str) -> None:
    """Guards that liveness and the API docs stay reachable without a token."""
    assert client.get(path).status_code == 200


def test_openapi_declares_bearer_security_on_every_users_operation(client: TestClient) -> None:
    """Guards that the docs show which routes need a token and how to send it."""
    spec = client.get("/openapi.json").json()

    scheme = spec["components"]["securitySchemes"]["Auth0AccessToken"]
    assert (scheme["type"], scheme["scheme"], scheme["bearerFormat"]) == ("http", "bearer", "JWT")
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            if path.startswith("/api/users"):
                assert operation["security"] == [{"Auth0AccessToken": []}], (method, path)
            else:
                assert "security" not in operation, (method, path)


def test_tokens_never_appear_in_logs(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """Guards that accepted and rejected tokens are logged by reason code only."""
    good, bad = viewer_token(), shared_signing_key().sign(access_claims(["read:users"], iss="x"))

    with caplog.at_level(logging.INFO):
        client.get("/api/users", headers=bearer(good))
        client.post("/api/users", json=AVERY, headers=bearer(good))
        client.get("/api/users", headers=bearer(bad))

    rejected = [r for r in caplog.records if r.getMessage() == "access token rejected"]
    assert [r.fields for r in rejected] == [{"reason": "InvalidIssuerError"}]
    denied = [r for r in caplog.records if r.getMessage() == "permission denied"]
    assert [r.fields for r in denied] == [{"required": "write:users"}]
    for token in (good, bad):
        for segment in token.split("."):
            assert segment not in caplog.text
