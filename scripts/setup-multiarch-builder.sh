#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# scripts/setup-multiarch-builder.sh
# -----------------------------------------------------------------------------
#
# Prepare a GitHub-hosted Ubuntu runner to build and run linux/arm64 images
# next to linux/amd64, without third-party actions (release workflow only):
#
#   1. install Ubuntu's qemu-user-static, which registers QEMU binfmt
#      handlers so arm64 binaries run (emulated) on the amd64 runner
#   2. create a BuildKit builder (docker-container driver): the default
#      Docker builder cannot push a multi-platform image index
#
# Emulated arm64 builds and runs are slower than native ones; the workflow's
# job timeouts allow for that.
# -----------------------------------------------------------------------------
set -euo pipefail

# 1.
sudo apt-get update -qq
sudo apt-get install -y -qq qemu-user-static >/dev/null
if [[ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]]; then
    echo "FAIL: QEMU arm64 binfmt handler is not registered" >&2
    exit 1
fi

# 2.
docker buildx create --name p2t-release --driver docker-container --use >/dev/null
docker buildx inspect --bootstrap p2t-release
