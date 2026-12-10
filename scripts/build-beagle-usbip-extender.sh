#!/usr/bin/env bash
# Rebuild the evaluated USB/IP userspace server from pinned upstream sources.
# This script builds only; image builders decide where to install the result.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
revision=52eeb5a84fa0c9e99fe178848c98bf2021a07512
expected=5940cc10e505529eff51582ecb27dfd33cae23b8d481fc3a27302cad4774ca2c
output="${1:-$root/dist/beagle-usbip-extender}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
if [[ -n "${BEAGLE_EXTENDER_ARCHIVE:-}" ]]; then
  cp -- "$BEAGLE_EXTENDER_ARCHIVE" "$tmp/source.tar.gz"
else
  curl --fail --silent --show-error --location --max-time 120 \
    "https://codeload.github.com/calibrae/extender/tar.gz/$revision" -o "$tmp/source.tar.gz"
fi
printf '%s  %s\n' "$expected" "$tmp/source.tar.gz" | sha256sum --check --status || {
  echo 'USB/IP source archive checksum does not match the pinned version' >&2
  exit 1
}
tar -xzf "$tmp/source.tar.gz" -C "$tmp"
src="$tmp/extender-$revision"
git -C "$src" apply --unidiff-zero --check "$root/third_party/usbip-extender/0001-preserve-active-configuration.patch"
git -C "$src" apply --unidiff-zero "$root/third_party/usbip-extender/0001-preserve-active-configuration.patch"
if [[ "${BEAGLE_EXTENDER_BOOTSTRAP_RUST:-0}" == 1 ]]; then
  [[ "$(uname -m)" == x86_64 ]] || { echo 'USB/IP builder currently supports x86_64 hosts' >&2; exit 1; }
  tool_dir="${BEAGLE_EXTENDER_TOOLCHAIN_DIR:-$root/.build/beagle-usbip-toolchain}"
  export RUSTUP_HOME="$tool_dir/rustup" CARGO_HOME="$tool_dir/cargo"
  if [[ ! -x "$CARGO_HOME/bin/rustup" ]]; then
    curl --fail --silent --show-error --location --max-time 120 \
      'https://static.rust-lang.org/rustup/archive/1.29.3/x86_64-unknown-linux-gnu/rustup-init' -o "$tmp/rustup-init"
    printf '%s  %s\n' 'b1c8cb14e30889e7e2999e6b69e62d9e9b9ffc0f4df8180564d306d9680e6c55' "$tmp/rustup-init" | sha256sum --check --status || {
      echo 'Rust installer checksum does not match the pinned version' >&2; exit 1;
    }
    chmod 0755 "$tmp/rustup-init"
    "$tmp/rustup-init" -y --profile minimal --default-toolchain 1.100.1 --no-modify-path >&2
  fi
  export PATH="$CARGO_HOME/bin:$PATH" RUSTUP_TOOLCHAIN=1.100.1
  rustup toolchain install 1.100.1 --profile minimal >&2
fi
command -v cargo >/dev/null || { echo 'Rust/Cargo is required to build the Android USB/IP backend' >&2; exit 1; }
# Build for the image's amd64 baseline. Newer builders may default to
# x86-64-v3 even in native dependencies' CPU detection routines.
export CFLAGS="${CFLAGS:+$CFLAGS }-march=x86-64 -mtune=generic"
export CXXFLAGS="${CXXFLAGS:+$CXXFLAGS }-march=x86-64 -mtune=generic"
export RUSTFLAGS="${RUSTFLAGS:+$RUSTFLAGS }-C target-cpu=x86-64"
cargo build --manifest-path "$src/extender/Cargo.toml" --release --locked -p extender-cli
target_dir="${CARGO_TARGET_DIR:-$src/extender/target}"
# Thin-client images currently use Debian 13 (glibc 2.41). Do not publish a
# host-built executable requiring a newer libc than the target image supplies.
required_glibc="$(readelf --version-info "$target_dir/release/extender" | grep -oE 'GLIBC_[0-9]+(\.[0-9]+)*' | sed 's/^GLIBC_//' | sort -Vu | tail -n1)"
[[ -n "$required_glibc" ]] || { echo 'Unable to determine extender glibc requirements' >&2; exit 1; }
if [[ "$(printf '%s\n' 2.41 "$required_glibc" | sort -V | tail -n1)" != 2.41 ]]; then
  echo "Extender needs glibc $required_glibc but the thin-client image provides 2.41; build on a compatible host" >&2
  exit 1
fi
install -D -m 0755 "$target_dir/release/extender" "$output"
printf 'Built experimental server: %s\n' "$output"
