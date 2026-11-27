"""
tests/unit/test_auth.py
-----------------------

Access-token verification (backend/auth.py) with locally signed RS256 tokens:

  - AccessTokenVerifier: valid Administrator/Viewer tokens; rejection of
    malformed, oversized, unsigned, wrong-algorithm, wrong-signature,
    tampered, expired, not-yet-valid, wrong-issuer, wrong-audience and ID
    tokens, missing claims and malformed permissions; key URLs in the token
    header are never followed
  - JwksKeyResolver: caching, TTL refresh, key rotation via unknown kid,
    refresh cooldown, outage backoff, stale keys during an outage, 503 when
    no usable key exists, filtering of non-signing keys, and the real
    PyJWKClient fetch failing closed

Route-level 401/403/503 behaviour is in tests/unit/test_auth_routes.py.
"""

import base64
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from backend import auth
from backend.auth import AccessTokenVerifier, JwksKeyResolver, Principal
from backend.errors import AuthenticationError, SigningKeysUnavailableError
from tests.support.tokens import (
    ADMIN_PERMISSIONS,
    TEST_AUTH0_AUDIENCE,
    TEST_CLIENT_ID,
    TEST_ISSUER,
    VIEWER_PERMISSIONS,
    StaticKeyResolver,
    TestSigningKey,
    access_claims,
    jwks_document,
)


@pytest.fixture(scope="module")
def signing_key() -> TestSigningKey:
    """The tenant's (test) signing key, shared by this module: RSA generation is slow."""
    return TestSigningKey(kid="tenant-key-1")


@pytest.fixture(scope="module")
def other_key() -> TestSigningKey:
    """An attacker's key pair, unknown to the verifier."""
    return TestSigningKey(kid="attacker-key")


@pytest.fixture
def verifier(signing_key: TestSigningKey) -> AccessTokenVerifier:
    """Verifier for the synthetic tenant, trusting only signing_key."""
    return AccessTokenVerifier(
        issuer=TEST_ISSUER,
        audience=TEST_AUTH0_AUDIENCE,
        key_resolver=StaticKeyResolver(signing_key),
    )


def _rejection(verifier: AccessTokenVerifier, token: str) -> str:
    """helper: verify a token that must fail and return the logged reason code."""
    with pytest.raises(AuthenticationError) as error:
        verifier.verify(token)
    assert error.value.missing is False
    return error.value.reason


def _b64(data: bytes) -> str:
    """helper: unpadded base64url, as used in JWT segments."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _hand_made_token(header: dict[str, Any], claims: dict[str, Any], sign: Callable) -> str:
    """helper: build a JWT by hand, for algorithms PyJWT refuses to produce."""
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    return f"{signing_input}.{_b64(sign(signing_input.encode()))}"


# --- valid tokens -------------------------------------------------------------------


def test_administrator_token_is_accepted(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards the happy path: a well-formed Administrator token yields its permissions."""
    principal = verifier.verify(signing_key.sign(access_claims(ADMIN_PERMISSIONS)))

    assert principal == Principal(
        subject="auth0|synthetic-test-user", permissions=frozenset(ADMIN_PERMISSIONS)
    )


def test_viewer_token_is_accepted(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards that a Viewer token carries read:users only."""
    principal = verifier.verify(signing_key.sign(access_claims(VIEWER_PERMISSIONS)))

    assert principal.permissions == frozenset({"read:users"})


def test_single_string_audience_is_accepted(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards that aud may be a plain string (Auth0 omits userinfo without openid)."""
    token = signing_key.sign(access_claims(VIEWER_PERMISSIONS, aud=TEST_AUTH0_AUDIENCE))

    assert verifier.verify(token).permissions == frozenset(VIEWER_PERMISSIONS)


def test_absent_permissions_claim_means_no_permissions(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards fail-closed RBAC: no permissions claim grants nothing (routes then answer 403)."""
    principal = verifier.verify(signing_key.sign(access_claims(None)))

    assert principal.permissions == frozenset()


def test_expiry_within_clock_skew_is_accepted(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Boundary: a token that expired less than the allowed skew ago still verifies."""
    now = int(time.time())
    claims = access_claims(VIEWER_PERMISSIONS, exp=now - auth.CLOCK_SKEW_SECONDS + 5)

    assert verifier.verify(signing_key.sign(claims)).subject


# --- malformed and unsigned tokens -----------------------------------------------------


@pytest.mark.parametrize(
    "token",
    ["", "not-a-jwt", "a.b.c", "e30.e30.", "Bearer abc"],
    ids=["empty", "no-dots", "garbage-segments", "empty-signature", "scheme-inside"],
)
def test_malformed_token_is_rejected(verifier: AccessTokenVerifier, token: str) -> None:
    """Guards that strings that are not JWTs are 401, never an exception."""
    assert _rejection(verifier, token) in {"malformed_token", "disallowed_algorithm"}


def test_oversized_token_is_rejected_before_parsing(verifier: AccessTokenVerifier) -> None:
    """Boundary: a token longer than MAX_TOKEN_LENGTH is refused without being decoded."""
    token = "a" * (auth.MAX_TOKEN_LENGTH + 1)

    assert _rejection(verifier, token) == "token_too_long"


def test_unsigned_alg_none_token_is_rejected(verifier: AccessTokenVerifier) -> None:
    """Guards against the classic alg=none bypass."""
    token = _hand_made_token(
        {"alg": "none", "typ": "JWT", "kid": "tenant-key-1"},
        access_claims(ADMIN_PERMISSIONS),
        lambda _signing_input: b"",
    )

    assert _rejection(verifier, token) == "disallowed_algorithm"


def test_hs256_signed_with_public_key_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards against algorithm confusion: HMAC 'signed' with the public RSA key."""
    public_pem = signing_key.public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    token = _hand_made_token(
        {"alg": "HS256", "typ": "JWT", "kid": signing_key.kid},
        access_claims(ADMIN_PERMISSIONS),
        lambda signing_input: hmac.new(public_pem, signing_input, hashlib.sha256).digest(),
    )

    assert _rejection(verifier, token) == "disallowed_algorithm"


def test_other_rsa_algorithm_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards the RS256-only allowlist even for a valid signature by the right key."""
    token = jwt.encode(
        access_claims(ADMIN_PERMISSIONS),
        signing_key.private_key,
        algorithm="RS512",
        headers={"kid": signing_key.kid},
    )

    assert _rejection(verifier, token) == "disallowed_algorithm"


# --- signatures and keys ----------------------------------------------------------------


def test_signature_from_another_key_is_rejected(
    verifier: AccessTokenVerifier, other_key: TestSigningKey
) -> None:
    """Guards signature checks: a token claiming the tenant's kid but signed elsewhere is 401."""
    token = other_key.sign(access_claims(ADMIN_PERMISSIONS), headers={"kid": "tenant-key-1"})

    assert _rejection(verifier, token) == "InvalidSignatureError"


def test_tampered_payload_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards that editing the claims (Viewer -> Administrator) breaks the signature."""
    header, _payload, signature = signing_key.sign(access_claims(VIEWER_PERMISSIONS)).split(".")
    forged_payload = _b64(json.dumps(access_claims(ADMIN_PERMISSIONS)).encode())

    assert _rejection(verifier, f"{header}.{forged_payload}.{signature}") == (
        "InvalidSignatureError"
    )


def test_missing_kid_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards that a token must name its signing key."""
    token = jwt.encode(access_claims(ADMIN_PERMISSIONS), signing_key.private_key, algorithm="RS256")

    assert _rejection(verifier, token) == "missing_key_id"


def test_unknown_kid_is_rejected(verifier: AccessTokenVerifier, other_key: TestSigningKey) -> None:
    """Guards that a key the tenant never published cannot verify anything."""
    assert _rejection(verifier, other_key.sign(access_claims(ADMIN_PERMISSIONS))) == (
        "unknown_signing_key"
    )


@pytest.mark.parametrize("header_name", ["jku", "x5u", "jwk"])
def test_key_location_in_token_header_is_ignored(
    signing_key: TestSigningKey, other_key: TestSigningKey, header_name: str
) -> None:
    """Guards that a token cannot point the verifier at its own keys (jku/x5u/jwk)."""
    looked_up: list[str] = []

    class RecordingResolver(StaticKeyResolver):
        """helper: StaticKeyResolver that records the kids it is asked for."""

        def get_signing_key(self, kid: str) -> Any:
            """helper: record, then resolve as usual."""
            looked_up.append(kid)
            return super().get_signing_key(kid)

    verifier = AccessTokenVerifier(
        issuer=TEST_ISSUER,
        audience=TEST_AUTH0_AUDIENCE,
        key_resolver=RecordingResolver(signing_key),
    )
    location: Any = other_key.jwk() if header_name == "jwk" else "https://attacker.invalid/jwks"
    token = other_key.sign(access_claims(ADMIN_PERMISSIONS), headers={header_name: location})

    assert _rejection(verifier, token) == "unknown_signing_key"
    # only the kid is used, and only against the trusted resolver
    assert looked_up == [other_key.kid]


def test_key_outage_propagates_as_unavailable(signing_key: TestSigningKey) -> None:
    """Guards fail-closed outages: a resolver that cannot get keys never yields a Principal."""

    class DownResolver:
        """helper: resolver whose key source is unreachable."""

        def get_signing_key(self, kid: str) -> Any:
            """helper: always report the outage."""
            raise SigningKeysUnavailableError("down")

    verifier = AccessTokenVerifier(
        issuer=TEST_ISSUER, audience=TEST_AUTH0_AUDIENCE, key_resolver=DownResolver()
    )

    with pytest.raises(SigningKeysUnavailableError):
        verifier.verify(signing_key.sign(access_claims(ADMIN_PERMISSIONS)))


# --- claims ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"exp": int(time.time()) - 3600}, "ExpiredSignatureError"),
        ({"nbf": int(time.time()) + 3600}, "ImmatureSignatureError"),
        ({"iat": int(time.time()) + 3600}, "ImmatureSignatureError"),
        ({"iss": "https://other-tenant.us.auth0.com/"}, "InvalidIssuerError"),
        ({"iss": TEST_ISSUER.rstrip("/")}, "InvalidIssuerError"),
        ({"aud": "https://some-other-api.test"}, "InvalidAudienceError"),
        ({"aud": [TEST_AUTH0_AUDIENCE.upper()]}, "InvalidAudienceError"),
    ],
    ids=[
        "expired",
        "not-yet-valid",
        "issued-in-future",
        "other-issuer",
        "issuer-without-slash",
        "other-audience",
        "audience-case-differs",
    ],
)
def test_wrong_claim_values_are_rejected(
    verifier: AccessTokenVerifier,
    signing_key: TestSigningKey,
    overrides: dict[str, Any],
    reason: str,
) -> None:
    """Guards exact issuer, audience and time checks on correctly signed tokens."""
    token = signing_key.sign(access_claims(ADMIN_PERMISSIONS, **overrides))

    assert _rejection(verifier, token) == reason


@pytest.mark.parametrize("claim", ["exp", "iat", "iss", "aud", "sub"])
def test_missing_required_claim_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey, claim: str
) -> None:
    """Guards that every required claim must be present, not just valid when present."""
    claims = access_claims(ADMIN_PERMISSIONS)
    del claims[claim]

    assert _rejection(verifier, signing_key.sign(claims)) == "MissingRequiredClaimError"


@pytest.mark.parametrize("subject", ["", 42], ids=["empty", "not-a-string"])
def test_invalid_subject_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey, subject: Any
) -> None:
    """Guards that the caller must be identified by a non-empty string subject."""
    token = signing_key.sign(access_claims(ADMIN_PERMISSIONS, sub=subject))

    assert _rejection(verifier, token) in {"invalid_subject", "InvalidSubjectError"}


def test_id_token_is_rejected_as_access_token(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey
) -> None:
    """Guards that an Auth0 ID token (audience = client ID) cannot call the API."""
    now = int(time.time())
    id_token_claims = {
        "iss": TEST_ISSUER,
        "sub": "auth0|synthetic-test-user",
        "aud": TEST_CLIENT_ID,
        "iat": now,
        "exp": now + 300,
        "nonce": "synthetic-nonce",
        "name": "Synthetic Reviewer",
    }

    assert _rejection(verifier, signing_key.sign(id_token_claims)) == "InvalidAudienceError"


@pytest.mark.parametrize(
    "permissions",
    ["read:users", {"read:users": True}, ["read:users", 7], None],
    ids=["string", "object", "non-string-item", "null"],
)
def test_malformed_permissions_claim_is_rejected(
    verifier: AccessTokenVerifier, signing_key: TestSigningKey, permissions: Any
) -> None:
    """Guards that a permissions claim of the wrong shape is a bad token, not a grant."""
    claims = {**access_claims(None), "permissions": permissions}

    assert _rejection(verifier, signing_key.sign(claims)) == "invalid_permissions_claim"


# --- JwksKeyResolver ---------------------------------------------------------------------


class FakeClock:
    """Controllable monotonic clock for cache timing tests."""

    def __init__(self) -> None:
        """Start at an arbitrary positive time."""
        self.now = 1000.0

    def __call__(self) -> float:
        """helper: current fake time."""
        return self.now

    def advance(self, seconds: float) -> None:
        """helper: move time forward."""
        self.now += seconds


class FakeJwksEndpoint:
    """Stands in for Auth0's JWKS URL: serves a document or fails, and counts fetches."""

    def __init__(self, *keys: TestSigningKey) -> None:
        """Serve the given keys until told otherwise."""
        self.document: Any = jwks_document(*keys)
        self.failing = False
        self.fetches = 0

    def __call__(self) -> Any:
        """helper: one fetch, as PyJWKClient.fetch_data would do it."""
        self.fetches += 1
        if self.failing:
            raise jwt.PyJWKClientConnectionError("Fail to fetch data from the url")
        return self.document


@pytest.fixture
def clock() -> FakeClock:
    """A fresh fake clock per test."""
    return FakeClock()


@pytest.fixture
def endpoint(signing_key: TestSigningKey) -> FakeJwksEndpoint:
    """A JWKS endpoint publishing the tenant key."""
    return FakeJwksEndpoint(signing_key)


@pytest.fixture
def resolver(endpoint: FakeJwksEndpoint, clock: FakeClock) -> JwksKeyResolver:
    """Resolver over the fake endpoint and clock."""
    return JwksKeyResolver("https://unused.invalid/jwks.json", fetch_jwks=endpoint, clock=clock)


def test_keys_are_fetched_once_and_cached(
    resolver: JwksKeyResolver, endpoint: FakeJwksEndpoint, signing_key: TestSigningKey
) -> None:
    """Guards caching: many lookups within the TTL cost one fetch."""
    for _ in range(5):
        resolver.get_signing_key(signing_key.kid)

    assert endpoint.fetches == 1


def test_cache_is_refreshed_after_ttl(
    resolver: JwksKeyResolver,
    endpoint: FakeJwksEndpoint,
    clock: FakeClock,
    signing_key: TestSigningKey,
) -> None:
    """Guards that cached keys are refetched once the TTL has passed."""
    resolver.get_signing_key(signing_key.kid)
    clock.advance(auth.JWKS_CACHE_TTL_SECONDS)
    resolver.get_signing_key(signing_key.kid)

    assert endpoint.fetches == 2


def test_rotated_key_is_found_by_refetching(
    resolver: JwksKeyResolver,
    endpoint: FakeJwksEndpoint,
    clock: FakeClock,
    signing_key: TestSigningKey,
) -> None:
    """Guards key rotation: an unknown kid triggers a refetch that finds the new key."""
    resolver.get_signing_key(signing_key.kid)
    rotated = TestSigningKey(kid="tenant-key-2")
    endpoint.document = jwks_document(signing_key, rotated)
    clock.advance(auth.JWKS_REFRESH_COOLDOWN_SECONDS)

    key = resolver.get_signing_key(rotated.kid)

    assert key.public_numbers() == rotated.public_key.public_numbers()
    assert endpoint.fetches == 2


def test_unknown_kids_do_not_refetch_within_cooldown(
    resolver: JwksKeyResolver,
    endpoint: FakeJwksEndpoint,
    clock: FakeClock,
    signing_key: TestSigningKey,
) -> None:
    """Guards against JWKS amplification: random kids refetch at most once per cooldown."""
    resolver.get_signing_key(signing_key.kid)
    for index in range(10):
        with pytest.raises(AuthenticationError):
            resolver.get_signing_key(f"random-{index}")
    assert endpoint.fetches == 1

    clock.advance(auth.JWKS_REFRESH_COOLDOWN_SECONDS)
    with pytest.raises(AuthenticationError):
        resolver.get_signing_key("random-after-cooldown")
    assert endpoint.fetches == 2


def test_outage_without_cached_keys_is_unavailable(
    resolver: JwksKeyResolver, endpoint: FakeJwksEndpoint, signing_key: TestSigningKey
) -> None:
    """Guards the approved 503 path: no cached key and JWKS unreachable."""
    endpoint.failing = True

    with pytest.raises(SigningKeysUnavailableError):
        resolver.get_signing_key(signing_key.kid)


def test_outage_backs_off_and_recovers(
    resolver: JwksKeyResolver,
    endpoint: FakeJwksEndpoint,
    clock: FakeClock,
    signing_key: TestSigningKey,
) -> None:
    """Guards that an outage is not hammered, and that keys work again once Auth0 is back."""
    endpoint.failing = True
    for _ in range(3):
        with pytest.raises(SigningKeysUnavailableError):
            resolver.get_signing_key(signing_key.kid)
    # requests during the backoff window fail fast without fetching
    assert endpoint.fetches == 1

    endpoint.failing = False
    clock.advance(auth.JWKS_FAILURE_BACKOFF_SECONDS)

    assert resolver.get_signing_key(signing_key.kid) is not None
    assert endpoint.fetches == 2


def test_cached_key_survives_outage_until_stale_limit(
    resolver: JwksKeyResolver,
    endpoint: FakeJwksEndpoint,
    clock: FakeClock,
    signing_key: TestSigningKey,
) -> None:
    """Guards stale-if-error: a cached key keeps working during an outage, up to the limit."""
    resolver.get_signing_key(signing_key.kid)
    endpoint.failing = True

    clock.advance(auth.JWKS_CACHE_TTL_SECONDS)
    assert resolver.get_signing_key(signing_key.kid) is not None

    clock.advance(auth.JWKS_MAX_STALE_AGE_SECONDS - auth.JWKS_CACHE_TTL_SECONDS)
    with pytest.raises(SigningKeysUnavailableError):
        resolver.get_signing_key(signing_key.kid)


def test_unknown_kid_during_outage_is_unavailable(
    resolver: JwksKeyResolver,
    endpoint: FakeJwksEndpoint,
    clock: FakeClock,
    signing_key: TestSigningKey,
) -> None:
    """Guards that a possibly-rotated kid during an outage is 503, not a false 401."""
    resolver.get_signing_key(signing_key.kid)
    endpoint.failing = True
    clock.advance(auth.JWKS_REFRESH_COOLDOWN_SECONDS)

    with pytest.raises(SigningKeysUnavailableError):
        resolver.get_signing_key("tenant-key-2")


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"keys": []},
        {"keys": "nope"},
        {"no": "keys"},
    ],
    ids=["not-an-object", "empty", "wrong-type", "no-keys-member"],
)
def test_unusable_jwks_document_is_unavailable(
    resolver: JwksKeyResolver, endpoint: FakeJwksEndpoint, document: Any
) -> None:
    """Guards that a broken JWKS response is treated as an outage, never as a key."""
    endpoint.document = document

    with pytest.raises(SigningKeysUnavailableError):
        resolver.get_signing_key("tenant-key-1")


def test_non_signing_and_non_rsa_keys_are_ignored(
    resolver: JwksKeyResolver, endpoint: FakeJwksEndpoint, signing_key: TestSigningKey
) -> None:
    """Guards key filtering: encryption keys and other key types are never used to verify."""
    encryption_key = {**TestSigningKey(kid="enc-key").jwk(), "use": "enc"}
    symmetric_key = {"kty": "oct", "kid": "hmac-key", "k": _b64(b"secret")}
    endpoint.document = {"keys": [signing_key.jwk(), encryption_key, symmetric_key]}

    assert resolver.get_signing_key(signing_key.kid) is not None
    for kid in ("enc-key", "hmac-key"):
        with pytest.raises(AuthenticationError):
            resolver.get_signing_key(kid)


def test_verifier_with_jwks_resolver_accepts_tenant_token(
    resolver: JwksKeyResolver, signing_key: TestSigningKey
) -> None:
    """Guards the production wiring: JWKS-resolved key + verifier accept a tenant token."""
    verifier = AccessTokenVerifier(
        issuer=TEST_ISSUER, audience=TEST_AUTH0_AUDIENCE, key_resolver=resolver
    )

    principal = verifier.verify(signing_key.sign(access_claims(ADMIN_PERMISSIONS)))

    assert principal.permissions == frozenset(ADMIN_PERMISSIONS)


def test_real_fetch_failure_fails_closed_without_logging_the_url(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Guards the default PyJWKClient fetcher: an unreachable JWKS URL is 503, logged by type."""
    # loopback discard port: the connection is refused at once, no network used
    resolver = JwksKeyResolver("http://127.0.0.1:9/.well-known/jwks.json")

    with (
        caplog.at_level(logging.WARNING, logger="backend.auth"),
        pytest.raises(SigningKeysUnavailableError),
    ):
        resolver.get_signing_key("tenant-key-1")

    [record] = [r for r in caplog.records if r.message == "jwks fetch failed"]
    assert record.fields == {"exception_type": "PyJWKClientConnectionError"}
    assert "127.0.0.1" not in caplog.text
