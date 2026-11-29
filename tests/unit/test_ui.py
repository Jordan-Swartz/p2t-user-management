"""Public runtime configuration must follow the tenant override and expose only SPA fields."""

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.settings import Settings


def test_public_settings_are_runtime_only() -> None:
    settings = Settings(
        auth0_domain="review.example.test",
        auth0_audience="https://example.test/review",
        auth0_spa_client_id="public-example",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/ui-config.json")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "domain": settings.auth0_domain,
            "audience": settings.auth0_audience,
            "clientId": settings.auth0_spa_client_id,
        }
        assert client.get("/api/users").status_code == 401
        assert client.get("/api/missing").status_code == 404


def test_api_only_configuration_keeps_user_routes_protected() -> None:
    with TestClient(create_app(Settings())) as client:
        assert client.get("/ui-config.json").status_code == 503
        assert client.get("/api/users").status_code == 401
