"""
tests/unit/test_health.py
-------------------------

GET /healthz: public liveness contract (status code, exact body, methods).
GET /readyz: reports 503 when the database cannot be reached (the unit-test
placeholder DATABASE_URL points at a closed loopback port); the 200 path runs
against real PostgreSQL in tests/integration/.
"""

import time

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.settings import Settings


@pytest.fixture
def client() -> TestClient:
    """Test client for an app built from defaults, ignoring any local .env."""
    return TestClient(create_app(Settings(_env_file=None)))


def test_healthz_returns_ok(client: TestClient) -> None:
    """Guards the liveness contract: 200 and exactly {"status": "ok"}."""
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ok"}


def test_healthz_rejects_writes(client: TestClient) -> None:
    """Guards that the health endpoint is read-only."""
    response = client.post("/healthz")

    assert response.status_code == 405


def test_unknown_path_returns_404(client: TestClient) -> None:
    """Guards that unknown routes are a plain 404, not a crash."""
    response = client.get("/does-not-exist")

    assert response.status_code == 404


def test_healthz_does_not_depend_on_the_database(client: TestClient) -> None:
    """Guards that liveness stays green while the database is unreachable."""
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200


def test_readyz_reports_unavailable_database_quickly(client: TestClient) -> None:
    """Guards that readiness fails closed with 503, a minimal body and a bounded wait."""
    started = time.perf_counter()

    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    # well inside the connect timeout: a refused connection must not hang
    assert time.perf_counter() - started < 5
