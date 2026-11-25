"""
tests/unit/test_health.py
-------------------------

GET /healthz: public liveness contract (status code, exact body, methods).
"""

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.settings import Settings


@pytest.fixture
def client() -> TestClient:
    """Test client for an app built from defaults, ignoring any local .env."""
    return TestClient(create_app(Settings(_env_file=None)))


def test_healthz_returns_ok(client: TestClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ok"}


def test_healthz_rejects_writes(client: TestClient) -> None:
    response = client.post("/healthz")

    assert response.status_code == 405


def test_unknown_path_returns_404(client: TestClient) -> None:
    response = client.get("/does-not-exist")

    assert response.status_code == 404
