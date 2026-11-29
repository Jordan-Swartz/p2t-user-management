#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# scripts/setup-multiarch-builder.sh
# -----------------------------------------------------------------------------
#
# Prepare a GitHub-hosted Ubuntu runner to build and run linux/arm64 images
# next to linux/amd64, without third-party actions (release workflow only):
#
#   1. install Ubuntu's static QEMU user emulators with their binfmt
#      handlers, so arm64 binaries run (emulated) on the amd64 runner. The
#      package is qemu-user-static on older releases and qemu-user-binfmt on
#      newer ones (where qemu-user-static no longer exists)
#   2. create a BuildKit builder (docker-container driver): the default
#      Docker builder cannot push a multi-platform image index
#
# Emulated arm64 builds and runs are slower than native ones; the workflow's
# job timeouts allow for that.
# -----------------------------------------------------------------------------
set -euo pipefail

# 1.
sudo apt-get update -qq
for package in qemu-user-binfmt qemu-user-static; do
    if apt-cache policy "$package" | grep -qE '^ *Candidate: *[^( ]'; then
        sudo apt-get install -y -qq "$package" >/dev/null
        break
    fi
done
if [[ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]]; then
    echo "FAIL: QEMU arm64 binfmt handler is not registered" >&2
    exit 1
fi
# the F (fix-binary) flag lets containers use the handler without QEMU inside them
grep -E '^(enabled|interpreter|flags)' /proc/sys/fs/binfmt_misc/qemu-aarch64

# 2.
docker buildx create --name p2t-release --driver docker-container --use >/dev/null
docker buildx inspect --bootstrap p2t-release
