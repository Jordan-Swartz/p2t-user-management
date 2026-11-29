#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# scripts/smoke.sh
# -----------------------------------------------------------------------------
#
# Bounded real-HTTP smoke check against the production image behind Compose,
# used by CI and runnable locally:
#
#   AUTH0_DOMAIN=... AUTH0_AUDIENCE=... docker compose -p p2t-smoke up -d --build --wait
#   scripts/smoke.sh                     # default BASE_URL=http://127.0.0.1:8000
#   docker compose -p p2t-smoke down -v
#
# The production image trusts only the configured Auth0 tenant's keys, and
# this script holds no real token, so it checks that the image is healthy and
# refuses access. Protected CRUD with signed tokens runs over real HTTP in the
# test-only harness instead (tests/integration/test_users_auth.py).
#
# Steps:
#   1. wait (bounded) until /readyz answers 200
#   2. /healthz and /readyz bodies; X-Request-ID header present
#   3. every /api/users operation without a token -> 401 + WWW-Authenticate
#   4. a token that is not a JWT -> 401 invalid_token
#   5. an RS256-shaped token with an unknown key ID and a fake signature ->
#      401 (keys fetched, kid unknown) or 503 (tenant unreachable); never 2xx
#   6. /docs is public; /openapi.json declares the bearer scheme
#   7. root HTML, its script and stylesheet, and the public runtime config
#
# Creates no records. Every curl call has a hard time limit, and the readiness
# wait has a fixed number of attempts, so a broken stack fails the script
# instead of hanging.
# -----------------------------------------------------------------------------
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
# per-request ceiling, in seconds (above the app's 3 s JWKS fetch timeout)
REQUEST_TIMEOUT=10
# readiness wait: attempts x 1 second
READY_ATTEMPTS=60
# a valid-looking body, so a 401 cannot be a side effect of validation
USER_BODY='{"name": "Smoke Test", "age": 42, "birth_state": "CO"}'

work_dir="$(mktemp -d)"
# helper: remove temp files on exit
cleanup() {
    rm -rf -- "$work_dir"
}
trap cleanup EXIT

# helper: send a request; sets STATUS and writes the body/headers to $work_dir
# usage: request METHOD PATH [BODY] [AUTHORIZATION]
request() {
    local method="$1" path="$2" body="${3:-}" authorization="${4:-}"
    local args=(--silent --show-error --max-time "$REQUEST_TIMEOUT" -X "$method"
        -o "$work_dir/body" -D "$work_dir/headers" -w '%{http_code}')
    if [[ -n "$body" ]]; then
        args+=(-H 'Content-Type: application/json' --data "$body")
    fi
    if [[ -n "$authorization" ]]; then
        args+=(-H "Authorization: $authorization")
    fi
    STATUS="$(curl "${args[@]}" "$BASE_URL$path")"
}

# helper: fail with a message unless the last request returned the given status
expect_status() {
    local expected="$1" label="$2"
    if [[ "$STATUS" != "$expected" ]]; then
        echo "FAIL: $label: expected HTTP $expected, got $STATUS" >&2
        cat "$work_dir/body" >&2 || true
        exit 1
    fi
    echo "ok:   $label ($STATUS)"
}

# helper: read one response header (case-insensitive), without the trailing CR
header() {
    grep -i "^$1:" "$work_dir/headers" | head -n1 | cut -d' ' -f2- | tr -d '\r'
}

# helper: fail unless the last body equals the expected JSON text exactly
expect_body() {
    local expected="$1" label="$2"
    if [[ "$(cat "$work_dir/body")" != "$expected" ]]; then
        echo "FAIL: $label: unexpected body: $(cat "$work_dir/body")" >&2
        exit 1
    fi
}

# helper: fail unless the last response carried the given WWW-Authenticate value
expect_challenge() {
    local expected="$1" label="$2"
    if [[ "$(header www-authenticate)" != "$expected" ]]; then
        echo "FAIL: $label: WWW-Authenticate was '$(header www-authenticate)'" >&2
        exit 1
    fi
}

# helper: base64url without padding (for the fake token below)
b64url() {
    printf '%s' "$1" | base64 | tr -d '=\n' | tr '/+' '_-'
}

# every protected operation: METHOD PATH BODY
operations=(
    "POST|/api/users|$USER_BODY"
    "GET|/api/users|"
    "GET|/api/users?birth_state=co|"
    "GET|/api/users/1|"
    "PUT|/api/users/1|$USER_BODY"
    "DELETE|/api/users/1|"
)

# 1. bounded wait for database readiness
for ((attempt = 1; attempt <= READY_ATTEMPTS; attempt++)); do
    if request GET /readyz 2>/dev/null && [[ "$STATUS" == 200 ]]; then
        break
    fi
    if ((attempt == READY_ATTEMPTS)); then
        echo "FAIL: /readyz not 200 after ${READY_ATTEMPTS}s (last status: ${STATUS:-none})" >&2
        exit 1
    fi
    sleep 1
done

# 2.
request GET /healthz
expect_status 200 "GET /healthz"
expect_body '{"status":"ok"}' "GET /healthz"
if [[ -z "$(header x-request-id)" ]]; then
    echo "FAIL: GET /healthz: missing X-Request-ID header" >&2
    exit 1
fi
request GET /readyz
expect_status 200 "GET /readyz"
expect_body '{"status":"ok"}' "GET /readyz"

# 3.
for operation in "${operations[@]}"; do
    IFS='|' read -r method path body <<<"$operation"
    request "$method" "$path" "$body"
    expect_status 401 "$method $path without a token"
    expect_body '{"detail":"Not authenticated"}' "$method $path without a token"
    expect_challenge 'Bearer' "$method $path without a token"
done

# 4.
request GET /api/users "" "Bearer not-a-jwt"
expect_status 401 "GET /api/users with a malformed token"
expect_body '{"detail":"Invalid access token"}' "malformed token"
expect_challenge 'Bearer error="invalid_token"' "malformed token"

# 5. well-formed header and claims, but a key ID no tenant has and a fake signature
fake_header="$(b64url '{"alg":"RS256","typ":"JWT","kid":"smoke-unknown-key"}')"
fake_claims="$(b64url '{"sub":"smoke","permissions":["read:users","write:users","delete:users"]}')"
fake_token="$fake_header.$fake_claims.$(b64url 'not-a-signature')"
for operation in "${operations[@]}"; do
    IFS='|' read -r method path body <<<"$operation"
    request "$method" "$path" "$body" "Bearer $fake_token"
    case "$STATUS" in
        401) expect_body '{"detail":"Invalid access token"}' "$method $path forged token" ;;
        503) expect_body '{"detail":"Service temporarily unavailable"}' "$method $path forged token" ;;
        *)
            echo "FAIL: $method $path with a forged token: expected 401 or 503, got $STATUS" >&2
            exit 1
            ;;
    esac
    echo "ok:   $method $path with a forged token refused ($STATUS)"
done

# 6.
request GET /docs
expect_status 200 "GET /docs"
request GET /openapi.json
expect_status 200 "GET /openapi.json"
if ! grep -qF '"Auth0AccessToken":{"type":"http"' "$work_dir/body"; then
    echo "FAIL: /openapi.json does not declare the Auth0AccessToken bearer scheme" >&2
    exit 1
fi
echo "ok:   OpenAPI declares bearer security"

# 7. Fetch the entry point and both referenced bundles from the actual runtime image.
request GET /
expect_status 200 "GET /"
grep -qi 'text/html' "$work_dir/headers"
grep -qF '<div id="root"></div>' "$work_dir/body"
script_path="$(sed -nE 's@.*src="(/assets/[a-zA-Z0-9_-]+\.js)".*@\1@p' "$work_dir/body")"
style_path="$(sed -nE 's@.*href="(/assets/[a-zA-Z0-9_-]+\.css)".*@\1@p' "$work_dir/body")"
if [[ -z "$script_path" || -z "$style_path" ]]; then
    echo "FAIL: root HTML must reference the compiled script and stylesheet" >&2
    exit 1
fi
request GET "$script_path"
expect_status 200 "GET compiled JavaScript"
[[ "$(header content-type)" == *javascript* && -s "$work_dir/body" ]]
request GET "$style_path"
expect_status 200 "GET compiled stylesheet"
[[ "$(header content-type)" == text/css* && -s "$work_dir/body" ]]
request GET /ui-config.json
expect_status 200 "GET /ui-config.json"
[[ "$(header cache-control)" == *no-store* ]]
python3 - "$work_dir/body" <<'CHECK_CONFIG'
import json
import os
import sys

with open(sys.argv[1], encoding="utf-8") as body:
    config = json.load(body)
settings = {"domain": "AUTH0_DOMAIN", "audience": "AUTH0_AUDIENCE", "clientId": "AUTH0_SPA_CLIENT_ID"}
if set(config) != set(settings):
    sys.exit("FAIL: unexpected public configuration fields")
for key, env in settings.items():
    if not isinstance(config[key], str) or not config[key].strip():
        sys.exit(f"FAIL: missing public {key}")
    if env in os.environ and config[key] != os.environ[env]:
        sys.exit(f"FAIL: public {key} differs from the supplied runtime setting")
CHECK_CONFIG

echo "smoke check passed"
