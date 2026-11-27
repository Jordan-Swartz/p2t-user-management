"""
backend/auth.py
---------------

Access-token verification and permission checks for the users API.

Auth0 issues the access tokens (Universal Login, Authorization Code + PKCE);
this module only verifies them. There is no password, session or cookie
handling here, and no switch that turns verification off.

Callers:
  - backend/main.py builds one AccessTokenVerifier (with a JwksKeyResolver for
    the configured tenant) per app and stores it on app.state.
  - backend/routes/users.py puts require_permission(...) on every route.
  - Tests pass create_app() a resolver holding locally generated test keys;
    the verifier and its checks are the same code either way.

Flow (one request):
  Authorization: Bearer <JWT>
        |
        v   1. HTTPBearer reads the header; missing or not Bearer -> 401
        |
        v   2. read the unverified header: alg must be RS256 and a kid must
        |      be present; any key URL in the token (jku, x5u, jwk) is ignored
        |
        v   3. look the kid up in the tenant's JWKS (cached, see
        |      JwksKeyResolver); unknown kid -> 401, keys unreachable and
        |      none cached -> 503 (never authorized)
        |
        v   4. verify signature + exp/iat/nbf + exact issuer + audience and
        |      require sub; anything wrong -> 401. ID tokens fail here: their
        |      audience is a client ID, not the API identifier
        |
        v   5. read the `permissions` claim (Auth0 RBAC); a wrong shape -> 401
        |
        v   6. require_permission: permission absent -> 403
  Principal(subject, permissions) available to the route

Lifecycle:
  The resolver's key cache lives as long as the app; the app owns it. JWKS
  fetches are synchronous, bounded by JWKS_FETCH_TIMEOUT_SECONDS, and run in
  FastAPI's threadpool (the dependencies below are plain `def`).
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWK, PyJWKClient, PyJWKSet
from jwt.exceptions import PyJWKClientError, PyJWKSetError

from backend.errors import AuthenticationError, PermissionDeniedError, SigningKeysUnavailableError

logger = logging.getLogger(__name__)

# --- Permissions (Auth0 API RBAC) ------------------------------------------------

# Viewer role: READ_USERS. Administrator role: all three.
READ_USERS = "read:users"
WRITE_USERS = "write:users"
DELETE_USERS = "delete:users"

# --- Limits ------------------------------------------------------------------------

# Auth0 signs access tokens with RS256; every other algorithm (none, HS256 with
# the public key as secret, ...) is refused before any key is looked up.
ALLOWED_ALGORITHMS = ("RS256",)
# claims a token must carry; exp/iat/iss/aud are then also checked for value
REQUIRED_CLAIMS = ("exp", "iat", "iss", "aud", "sub")
# tolerated clock difference between Auth0 and this server
CLOCK_SKEW_SECONDS = 30
# Auth0 access tokens are around 1 KB; anything far larger is not one of them,
# so it is rejected before being parsed.
MAX_TOKEN_LENGTH = 8192

# JWKS cache: keys are reused for CACHE_TTL, then refetched. If a refetch fails,
# keys fetched within MAX_STALE_AGE keep working (Auth0 briefly unreachable
# should not lock everyone out); after that requests get 503.
JWKS_FETCH_TIMEOUT_SECONDS = 3.0
JWKS_CACHE_TTL_SECONDS = 600.0
JWKS_MAX_STALE_AGE_SECONDS = 3600.0
# An unknown kid may mean Auth0 rotated its keys, so it triggers a refetch,
# but at most once per cooldown: random kids cannot make us hammer Auth0.
JWKS_REFRESH_COOLDOWN_SECONDS = 30.0
# after a failed fetch, wait this long before trying again (requests that
# have no usable cached key get 503 straight away meanwhile)
JWKS_FAILURE_BACKOFF_SECONDS = 5.0


# --- Key resolution -----------------------------------------------------------------


class SigningKeyResolver(Protocol):
    """Anything that maps a token's kid to a public verification key."""

    def get_signing_key(self, kid: str) -> Any:
        """Return the key for kid; raise AuthenticationError or SigningKeysUnavailableError."""
        ...


class JwksKeyResolver:
    """Signing keys from the tenant's fixed JWKS URL, cached with rotation and outage handling."""

    def __init__(
        self,
        jwks_url: str,
        *,
        fetch_jwks: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """
        jwks_url: fixed https URL derived from settings (never from a token).
        fetch_jwks: returns the JWKS document; defaults to PyJWKClient's
                    bounded, redirect-refusing fetch (tests pass a fake).
        clock: monotonic seconds (tests pass a controllable one).
        """
        if fetch_jwks is None:
            # PyJWKClient is only used as the HTTP fetcher; caching is ours
            fetch_jwks = PyJWKClient(
                jwks_url, cache_jwk_set=False, timeout=JWKS_FETCH_TIMEOUT_SECONDS
            ).fetch_data
        self._fetch_jwks = fetch_jwks
        self._clock = clock
        # requests run in a threadpool; one lock keeps the cache consistent and
        # makes concurrent misses share one fetch instead of each fetching
        self._lock = threading.Lock()
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at: float | None = None
        self._last_attempt: float | None = None
        self._last_failed = False

    def get_signing_key(self, kid: str) -> Any:
        """Return the public key for kid, refreshing the cache when it is old or misses."""
        with self._lock:
            now = self._clock()
            # a) cache empty or older than its TTL: refetch (falls back to stale keys)
            if self._fetched_at is None or now - self._fetched_at >= JWKS_CACHE_TTL_SECONDS:
                self._refresh(now)
            # b) unknown kid: maybe a rotation, refetch at most once per cooldown
            if kid not in self._keys and self._may_retry(now, JWKS_REFRESH_COOLDOWN_SECONDS):
                self._refresh(now)
            key = self._usable_keys(now).get(kid)
            if key is not None:
                return key.key
            # c) no key: if the latest fetch succeeded, the kid is simply not
            #    Auth0's (bad token, 401); if it failed, we cannot tell (503)
            if not self._last_failed:
                raise AuthenticationError("unknown_signing_key")
            raise SigningKeysUnavailableError("no usable signing key")

    def _may_retry(self, now: float, cooldown: float) -> bool:
        """helper: whether enough time has passed since the last fetch attempt."""
        if self._last_attempt is None:
            return True
        wait = JWKS_FAILURE_BACKOFF_SECONDS if self._last_failed else cooldown
        return now - self._last_attempt >= wait

    def _usable_keys(self, now: float) -> dict[str, PyJWK]:
        """helper: the cached keys, or none once they are older than the stale limit."""
        if self._fetched_at is None or now - self._fetched_at >= JWKS_MAX_STALE_AGE_SECONDS:
            return {}
        return self._keys

    def _refresh(self, now: float) -> None:
        """helper: fetch and parse the JWKS; on failure keep the old keys and log once."""
        if not self._may_retry(now, 0.0):
            return
        self._last_attempt = now
        try:
            document = self._fetch_jwks()
            if not isinstance(document, dict):
                raise PyJWKSetError("JWKS response is not a JSON object")
            keys = {
                key.key_id: key
                for key in PyJWKSet.from_dict(document).keys
                # signing keys with an id, of the one family we accept
                if key.key_id and key.public_key_use in ("sig", None) and key.key_type == "RSA"
            }
            if not keys:
                raise PyJWKSetError("JWKS has no RSA signing keys")
        except (PyJWKClientError, PyJWKSetError, ValueError, TypeError) as exc:
            # PyJWKClientConnectionError (timeout, refused, HTTP error) is a
            # PyJWKClientError; messages may hold URLs, so log the type only
            self._last_failed = True
            logger.warning(
                "jwks fetch failed",
                extra={"fields": {"exception_type": type(exc).__name__}},
            )
            return
        self._keys = keys
        self._fetched_at = now
        self._last_failed = False


# --- Token verification -------------------------------------------------------------


@dataclass(frozen=True)
class Principal:
    """The verified caller: Auth0 subject and granted permissions."""

    subject: str
    permissions: frozenset[str]


class AccessTokenVerifier:
    """Verifies Auth0 access tokens for one issuer and audience."""

    def __init__(self, *, issuer: str, audience: str, key_resolver: SigningKeyResolver) -> None:
        """issuer/audience come from Settings; key_resolver supplies the public keys."""
        self.issuer = issuer
        self.audience = audience
        self.key_resolver = key_resolver

    def verify(self, token: str) -> Principal:
        """Return the Principal for a valid token; raise AuthenticationError otherwise."""
        if len(token) > MAX_TOKEN_LENGTH:
            raise AuthenticationError("token_too_long")

        # 2. header checks before touching any key
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError:
            raise AuthenticationError("malformed_token") from None
        if header.get("alg") not in ALLOWED_ALGORITHMS:
            raise AuthenticationError("disallowed_algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError("missing_key_id")

        # 3. may raise AuthenticationError (unknown kid) or SigningKeysUnavailableError
        key = self.key_resolver.get_signing_key(kid)

        # 4. signature and registered claims
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=list(ALLOWED_ALGORITHMS),
                audience=self.audience,
                issuer=self.issuer,
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": list(REQUIRED_CLAIMS)},
            )
        except jwt.InvalidTokenError as exc:
            # the class name (e.g. ExpiredSignatureError) is a safe reason code
            raise AuthenticationError(type(exc).__name__) from None

        subject = claims["sub"]
        if not isinstance(subject, str) or not subject:
            raise AuthenticationError("invalid_subject")

        # 5. absent claim = no permissions (403 later); malformed claim = bad token
        permissions = claims.get("permissions", [])
        if not isinstance(permissions, list) or not all(isinstance(p, str) for p in permissions):
            raise AuthenticationError("invalid_permissions_claim")
        return Principal(subject=subject, permissions=frozenset(permissions))


# --- FastAPI dependencies ------------------------------------------------------------

# auto_error=False: we raise our own 401 (with WWW-Authenticate) instead of
# FastAPI's default; the scheme also documents bearer auth in OpenAPI
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="Auth0AccessToken",
    bearerFormat="JWT",
    description="Auth0 access token issued for this API's audience.",
)


def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> Principal:
    """Authenticate the request with the app's verifier; 401 when no bearer token is sent."""
    # 1.
    if credentials is None:
        raise AuthenticationError("missing_token", missing=True)
    verifier: AccessTokenVerifier = request.app.state.token_verifier
    return verifier.verify(credentials.credentials)


def require_permission(permission: str) -> Callable[..., Principal]:
    """Build a route dependency that requires one Auth0 permission (403 if absent)."""

    def check_permission(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
        """helper: 6. compare the token's permissions with the one this route needs."""
        if permission not in principal.permissions:
            raise PermissionDeniedError(permission)
        return principal

    return check_permission
