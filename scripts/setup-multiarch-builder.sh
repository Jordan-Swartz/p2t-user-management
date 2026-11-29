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
apt-cache search --names-only '^qemu-user' || true
installed=""
for package in qemu-user-binfmt qemu-user-static; do
    if sudo apt-get install -y -qq --no-install-recommends "$package" >/dev/null; then
        installed="$package"
        break
    fi
done
echo "$(grep -m1 PRETTY_NAME /etc/os-release): installed ${installed:-no QEMU package}"
# the package registers its handlers through systemd-binfmt; make sure they are loaded
if [[ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]] && command -v systemctl >/dev/null; then
    sudo systemctl restart systemd-binfmt || true
fi
if [[ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]]; then
    echo "FAIL: QEMU arm64 binfmt handler is not registered" >&2
    ls /proc/sys/fs/binfmt_misc >&2 || true
    exit 1
fi
# the F (fix-binary) flag lets containers use the handler without QEMU inside them
grep -E '^(enabled|interpreter|flags)' /proc/sys/fs/binfmt_misc/qemu-aarch64

# 2.
docker buildx create --name p2t-release --driver docker-container --use >/dev/null
docker buildx inspect --bootstrap p2t-release
