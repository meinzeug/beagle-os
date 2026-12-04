# Experimental USB/IP server patch

Upstream: <https://github.com/calibrae/extender>, v0.1.0, commit
`52eeb5a84fa0c9e99fe178848c98bf2021a07512`, dual MIT/Apache-2.0.
License copies are included here. The patch and its hardware-test limits are
documented in `docs/usbip-userspace-evaluation.md`.

`scripts/build-beagle-usbip-extender.sh` verifies the exact source archive,
applies the local patch, and builds using the upstream locked Cargo dependency
set. `scripts/ensure-beagle-usbip-extender.sh` additionally pins a Rust
toolchain and caches the result for the thin-client image builders.
`BEAGLE_EXTENDER_ARCHIVE` can point to a cached copy of the same hash-verified
upstream archive. Hardware-test limits and the remaining reboot/fresh-image
verification are described in the evaluation document.
