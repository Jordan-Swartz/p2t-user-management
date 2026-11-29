#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# scripts/verify-image.sh
# -----------------------------------------------------------------------------
#
# Verify one prebuilt API image without rebuilding it: run it with the real
# compose.yaml stack (through compose.release.yaml) against a fresh,
# disposable database, then run the existing HTTP smoke check.
#
#   scripts/verify-image.sh IMAGE EXPECTED_REVISION [PLATFORM]
#
#   IMAGE              reference to run, e.g. ghcr.io/...@sha256:<digest>
#   EXPECTED_REVISION  commit SHA the image must report
#   PLATFORM           optional, e.g. linux/arm64 (runs the whole stack on
#                      that platform; needs QEMU on a different host)
#
# Used by the release workflow (candidate images on pull requests, published
# digests after release) and runnable locally for the Jordan Gate.
#
# Steps:
#   1. start db + api from IMAGE in a separate Compose project (p2t-verify),
#      with an empty volume; --wait is bounded by WAIT_TIMEOUT
#   2. the running API container: OCI revision label, APP_REVISION and CPU
#      architecture (read from the container, so a multi-platform digest is
#      checked for the platform that actually runs)
#   3. non-root UID 10001 and no tests/ in /app
#   4. scripts/smoke.sh (health, readiness, 401 on every protected route,
#      forged token refused, docs, UI root and public config)
#   5. always: print logs on failure, then remove containers and the volume
#
# Auth0 settings come from compose.yaml (the public reviewer tenant) unless
# AUTH0_* are set in the environment. No token or secret is used: the smoke
# only proves that the image starts, serves the UI and refuses access.
# -----------------------------------------------------------------------------
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "usage: $0 IMAGE EXPECTED_REVISION [PLATFORM]" >&2
    exit 2
fi
IMAGE="$1"
EXPECTED_REVISION="$2"
PLATFORM="${3:-}"

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
# emulated stacks start much more slowly than native ones
WAIT_TIMEOUT="${WAIT_TIMEOUT:-300}"

export P2T_IMAGE="$IMAGE"
if [[ -n "$PLATFORM" ]]; then
    # applies to every service (db and api), so the whole stack runs on PLATFORM
    export DOCKER_DEFAULT_PLATFORM="$PLATFORM"
fi
compose=(docker compose -p p2t-verify
    -f "$repo_root/compose.yaml" -f "$repo_root/compose.release.yaml")

# helper: print diagnostics if a step failed, then always remove the project
finish() {
    local status=$?
    if ((status != 0)); then
        "${compose[@]}" logs --no-color || true
    fi
    "${compose[@]}" down -v --remove-orphans || true
    exit "$status"
}
trap finish EXIT

# helper: fail with a message unless the two values are equal
expect_equal() {
    local actual="$1" expected="$2" label="$3"
    if [[ "$actual" != "$expected" ]]; then
        echo "FAIL: $label: expected '$expected', got '$actual'" >&2
        exit 1
    fi
    echo "ok:   $label ($actual)"
}

# 1. a leftover project from an interrupted run must not reuse old data
"${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
"${compose[@]}" up --detach --wait --wait-timeout "$WAIT_TIMEOUT"

# 2.
container_id="$("${compose[@]}" ps -q api)"
expect_equal "$(docker inspect --format \
    '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$container_id")" \
    "$EXPECTED_REVISION" "image revision label"
expect_equal "$("${compose[@]}" exec -T api printenv APP_REVISION)" \
    "$EXPECTED_REVISION" "container APP_REVISION"
if [[ -n "$PLATFORM" ]]; then
    machine="$("${compose[@]}" exec -T api uname -m)"
    case "$machine" in
        x86_64) machine=amd64 ;;
        aarch64) machine=arm64 ;;
    esac
    expect_equal "linux/$machine" "$PLATFORM" "container platform"
fi

# 3.
expect_equal "$("${compose[@]}" exec -T api id -u)" "10001" "container user ID"
if "${compose[@]}" exec -T api test -e /app/tests; then
    echo "FAIL: the runtime image contains /app/tests" >&2
    exit 1
fi
echo "ok:   runtime image has no test code"

# 4.
"$repo_root/scripts/smoke.sh"
echo "image verified: $IMAGE"
