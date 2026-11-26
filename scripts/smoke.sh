#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# scripts/smoke.sh
# -----------------------------------------------------------------------------
#
# Bounded real-HTTP smoke check against a running stack (the production image
# behind Compose), used by CI and runnable locally:
#
#   docker compose -p p2t-smoke up -d --build --wait
#   scripts/smoke.sh                     # default BASE_URL=http://127.0.0.1:8000
#   docker compose -p p2t-smoke down -v
#
# Steps:
#   1. wait (bounded) until /readyz answers 200
#   2. /healthz and /readyz bodies
#   3. POST a synthetic user: 201, Location and X-Request-ID headers
#   4. GET the Location: 200 and the same record
#   5. missing ID -> 404; invalid body and invalid ID -> 422
#
# Every curl call has a hard time limit, and the readiness wait has a fixed
# number of attempts, so a broken stack fails the script instead of hanging.
# Only synthetic data is sent; run it against a disposable stack.
# -----------------------------------------------------------------------------
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000}"
# per-request ceiling, in seconds
REQUEST_TIMEOUT=5
# readiness wait: attempts x 1 second
READY_ATTEMPTS=60

work_dir="$(mktemp -d)"
trap 'rm -rf -- "$work_dir"' EXIT

# helper: send a request; sets STATUS and writes the body/headers to $work_dir
request() {
    local method="$1" path="$2" body="${3:-}"
    local args=(--silent --show-error --max-time "$REQUEST_TIMEOUT" -X "$method"
        -o "$work_dir/body" -D "$work_dir/headers" -w '%{http_code}')
    if [[ -n "$body" ]]; then
        args+=(-H 'Content-Type: application/json' --data "$body")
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
request GET /readyz
expect_status 200 "GET /readyz"
expect_body '{"status":"ok"}' "GET /readyz"

# 3.
request POST /api/users '{"name": " Smoke Test ", "age": 42, "birth_state": "co"}'
expect_status 201 "POST /api/users"
location="$(header location)"
request_id="$(header x-request-id)"
if [[ ! "$location" =~ ^/api/users/[1-9][0-9]*$ ]] || [[ -z "$request_id" ]]; then
    echo "FAIL: POST /api/users: missing Location or X-Request-ID header" >&2
    exit 1
fi
created="$(cat "$work_dir/body")"
user_id="${location##*/}"
expect_body "{\"id\":$user_id,\"name\":\"Smoke Test\",\"age\":42,\"birth_state\":\"CO\"}" \
    "POST /api/users"

# 4.
request GET "$location"
expect_status 200 "GET $location"
expect_body "$created" "GET $location"

# 5.
request GET /api/users/2147483647
expect_status 404 "GET missing user"
request POST /api/users '{"name": "Smoke Test", "age": "42", "birth_state": "CO"}'
expect_status 422 "POST invalid body"
request GET /api/users/0
expect_status 422 "GET invalid id"

echo "smoke check passed"
