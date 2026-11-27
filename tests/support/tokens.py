"""
tests/support/tokens.py
-----------------------

Test-only signing keys and access tokens (never shipped: the runtime image
does not copy tests/).

Each TestSigningKey is a fresh RSA key pair generated in memory for the test
run, so no private key exists in the repository. StaticKeyResolver hands its
public key to the real AccessTokenVerifier through create_app(key_resolver=...),
so signed test tokens exercise the same signature, claim and permission checks
as Auth0 tokens. Nothing here is reachable from the production entry point.

Used by tests/unit/ (verifier, route RBAC) and tests/integration/ (protected
CRUD against PostgreSQL, real-HTTP harness).
"""

import functools
import time
import uuid
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from backend.auth import DELETE_USERS, READ_USERS, WRITE_USERS
from backend.errors import AuthenticationError
from backend.main import create_app
from backend.settings import Settings

# synthetic tenant values; no request is ever sent to this domain in tests
TEST_AUTH0_DOMAIN = "p2t-test.us.auth0.com"
TEST_AUTH0_AUDIENCE = "https://p2t-user-management.test/api"
TEST_ISSUER = f"https://{TEST_AUTH0_DOMAIN}/"
# what an Auth0 ID token carries as audience: the client ID, not the API
TEST_CLIENT_ID = "test-spa-client-id"

VIEWER_PERMISSIONS = [READ_USERS]
ADMIN_PERMISSIONS = [READ_USERS, WRITE_USERS, DELETE_USERS]
# small but realistic token lifetime
TOKEN_LIFETIME_SECONDS = 300
# 2048 bits: Auth0's size; generated once per key, fast enough for tests
RSA_KEY_BITS = 2048


class TestSigningKey:
    """An in-memory RSA key pair with a key ID, standing in for one Auth0 signing key."""

    __test__ = False  # not a pytest test class despite the name

    def __init__(self, kid: str | None = None) -> None:
        """Generate the key pair; kid defaults to a random ID."""
        self.kid = kid or uuid.uuid4().hex
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=RSA_KEY_BITS)
        self.public_key = self.private_key.public_key()

    def jwk(self) -> dict[str, Any]:
        """helper: the public key as a JWKS entry, as Auth0 publishes it."""
        entry = RSAAlgorithm.to_jwk(self.public_key, as_dict=True)
        entry.update({"kid": self.kid, "use": "sig", "alg": "RS256"})
        return entry

    def sign(self, claims: dict[str, Any], *, headers: dict[str, Any] | None = None) -> str:
        """helper: RS256-sign claims with this key, kid in the header unless overridden."""
        header = {"kid": self.kid, **(headers or {})}
        return jwt.encode(claims, self.private_key, algorithm="RS256", headers=header)


def jwks_document(*keys: TestSigningKey) -> dict[str, Any]:
    """helper: a JWKS response body containing the given public keys."""
    return {"keys": [key.jwk() for key in keys]}


class StaticKeyResolver:
    """Resolver over a fixed set of test keys; unknown kid behaves like Auth0's JWKS miss."""

    def __init__(self, *keys: TestSigningKey) -> None:
        """Index the public keys by kid."""
        self.keys = {key.kid: key.public_key for key in keys}

    def get_signing_key(self, kid: str) -> Any:
        """helper: return the public key for kid or reject the token."""
        try:
            return self.keys[kid]
        except KeyError:
            raise AuthenticationError("unknown_signing_key") from None


def access_claims(
    permissions: list[str] | None = None,
    *,
    lifetime: int = TOKEN_LIFETIME_SECONDS,
    **overrides: Any,
) -> dict[str, Any]:
    """helper: claims shaped like an Auth0 RBAC access token; overrides replace or add claims."""
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": TEST_ISSUER,
        "sub": "auth0|synthetic-test-user",
        # Auth0 adds the userinfo audience when openid is requested
        "aud": [TEST_AUTH0_AUDIENCE, f"https://{TEST_AUTH0_DOMAIN}/userinfo"],
        "iat": now,
        "exp": now + lifetime,
        "scope": "openid profile",
    }
    if permissions is not None:
        claims["permissions"] = permissions
    claims.update(overrides)
    return claims


def bearer(token: str) -> dict[str, str]:
    """helper: Authorization header for a token."""
    return {"Authorization": f"Bearer {token}"}


# --- shared key and ready-made tokens ------------------------------------------------


@functools.cache
def shared_signing_key() -> TestSigningKey:
    """helper: one test-tenant key per test process (RSA generation is slow)."""
    return TestSigningKey(kid="test-tenant-key")


def make_test_key_resolver() -> StaticKeyResolver:
    """helper: resolver trusting only the shared test-tenant key, for create_app(key_resolver=)."""
    return StaticKeyResolver(shared_signing_key())


def admin_token() -> str:
    """helper: fresh Administrator access token (read, write and delete)."""
    return shared_signing_key().sign(access_claims(ADMIN_PERMISSIONS))


def viewer_token() -> str:
    """helper: fresh Viewer access token (read only)."""
    return shared_signing_key().sign(access_claims(VIEWER_PERMISSIONS))


def admin_client(settings: Settings) -> TestClient:
    """helper: TestClient for a fresh app trusting the test key, sending an Administrator token."""
    app = create_app(settings, key_resolver=make_test_key_resolver())
    return TestClient(app, headers=bearer(admin_token()))
