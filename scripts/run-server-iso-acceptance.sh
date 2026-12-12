#!/usr/bin/env bash
# Run the two QEMU boots as the runner with persistent access to its KVM device.
set -euo pipefail

iso="${1:?expected a server ISO}"
screenshot="${2:?expected the screenshot destination}"
shift 2
npm ci --prefix website
command=(python3 scripts/test-server-iso-install.py "$iso" --browser-screenshot "$screenshot" "$@")
if [[ -c /dev/kvm && -n "${GITHUB_ACTIONS:-}" ]]; then
    sudo groupadd -f kvm
    sudo usermod -aG kvm "$(id -un)"
    sudo chgrp kvm /dev/kvm
    sudo chmod g+rw /dev/kvm
    sg kvm -c "$(printf '%q ' "${command[@]}")"
else
    "${command[@]}"
fi
