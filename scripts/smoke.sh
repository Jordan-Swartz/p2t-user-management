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
#   6. POST a second user in another state; the list holds both, the
#      birth_state filter (lower case, normalized) returns only one state,
#      an invalid filter is 422
#   7. PUT the first user: 200, same ID; GET shows the replacement
#   8. DELETE it: 204 with an empty body; GET, PUT and DELETE again are 404
#
# Cleanup: an EXIT trap deletes every user this script created (best effort,
# also when a step fails), so repeated runs do not accumulate records.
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
# IDs of users this script created, deleted again by cleanup()
created_ids=()

# helper: delete the users this run created (ignoring failures), then remove temp files
cleanup() {
    local id
    for id in "${created_ids[@]}"; do
        curl --silent --output /dev/null --max-time "$REQUEST_TIMEOUT" \
            -X DELETE "$BASE_URL/api/users/$id" || true
    done
    rm -rf -- "$work_dir"
}
trap cleanup EXIT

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

# helper: fail unless the last body contains the given text
expect_contains() {
    local needle="$1" label="$2"
    if ! grep -qF -- "$needle" "$work_dir/body"; then
        echo "FAIL: $label: body lacks $needle: $(cat "$work_dir/body")" >&2
        exit 1
    fi
}

# helper: POST a user, expect 201, remember its ID for cleanup; sets USER_ID and USER_JSON
create_user() {
    local body="$1" label="$2" location
    request POST /api/users "$body"
    expect_status 201 "$label"
    location="$(header location)"
    if [[ ! "$location" =~ ^/api/users/[1-9][0-9]*$ ]]; then
        echo "FAIL: $label: missing or malformed Location header" >&2
        exit 1
    fi
    USER_ID="${location##*/}"
    USER_JSON="$(cat "$work_dir/body")"
    created_ids+=("$USER_ID")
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
create_user '{"name": " Smoke Test ", "age": 42, "birth_state": "co"}' "POST /api/users"
if [[ -z "$(header x-request-id)" ]]; then
    echo "FAIL: POST /api/users: missing X-Request-ID header" >&2
    exit 1
fi
created="$USER_JSON"
user_id="$USER_ID"
location="/api/users/$user_id"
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

# 6.
create_user '{"name": "Smoke Other", "age": 7, "birth_state": "VT"}' "POST second user"
other="$USER_JSON"
request GET /api/users
expect_status 200 "GET /api/users"
expect_contains "$created" "GET /api/users"
expect_contains "$other" "GET /api/users"
request GET "/api/users?birth_state=co"
expect_status 200 "GET /api/users?birth_state=co"
expect_contains "$created" "filter CO"
# every record returned must be from CO (other runs' data may also be present)
states="$(grep -oE '"birth_state":"[A-Z]{2}"' "$work_dir/body" | sort -u)"
if [[ "$states" != '"birth_state":"CO"' ]]; then
    echo "FAIL: filter CO returned other states: $states" >&2
    exit 1
fi
request GET "/api/users?birth_state=ZZ"
expect_status 422 "GET invalid filter"

# 7.
request PUT "$location" '{"name": "Smoke Updated", "age": 43, "birth_state": "nm"}'
expect_status 200 "PUT $location"
updated="{\"id\":$user_id,\"name\":\"Smoke Updated\",\"age\":43,\"birth_state\":\"NM\"}"
expect_body "$updated" "PUT $location"
request GET "$location"
expect_status 200 "GET after PUT"
expect_body "$updated" "GET after PUT"

# 8.
request DELETE "$location"
expect_status 204 "DELETE $location"
if [[ -s "$work_dir/body" ]]; then
    echo "FAIL: DELETE $location: expected an empty body" >&2
    exit 1
fi
request GET "$location"
expect_status 404 "GET deleted user"
request PUT "$location" '{"name": "Smoke Updated", "age": 43, "birth_state": "NM"}'
expect_status 404 "PUT deleted user"
request DELETE "$location"
expect_status 404 "DELETE deleted user again"

echo "smoke check passed"
