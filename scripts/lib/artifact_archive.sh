# shellcheck shell=bash
# Publish the new inode only when tar has finished. Existing downloads keep
# reading the previous complete file even when a rolling alias is refreshed.
beagle_write_tar_gz() (
  set -e
  local output="$1" temporary
  shift
  temporary="$(mktemp -- "${output%/*}/.beagle-archive.XXXXXXXX")"
  trap 'rm -f -- "$temporary"' EXIT
  tar -czf "$temporary" "$@" || exit $?
  chmod 0644 "$temporary"
  mv -fT -- "$temporary" "$output"
)

# Kiosk build output and the deployed checkout can change while gzip runs.
# Archive a private copy and leave the published inode intact on any failure.
beagle_write_source_tar_gz() (
  set -e
  local output="$1" root="$2" work="$3" staged before after attempt status
  shift 3
  staged="$(mktemp -d -- "$work/.beagle-source.XXXXXXXX")"
  trap 'rm -rf -- "$staged"' EXIT
  cd "$root"
  for attempt in 1 2; do
    if [[ "$attempt" == 2 ]]; then
      echo "Retrying source snapshot after a concurrent checkout change." >&2
    fi
    before="$(git rev-parse --verify HEAD 2>/dev/null || true)"
    status=0
    rsync -aR --delete --exclude='/docs/refactor' --exclude='/docs/lasthope' \
      -- "$@" "$staged/" || status=$?
    after="$(git rev-parse --verify HEAD 2>/dev/null || true)"
    if [[ "$status" == 0 && "$before" == "$after" ]]; then
      beagle_write_tar_gz "$output" -C "$staged" -- "$@" || exit $?
      exit 0
    fi
    # rsync code 24 means a source file vanished during the snapshot.
    [[ "$status" == 0 || "$status" == 24 ]] || exit "$status"
  done
  echo "Source checkout changed during both snapshot attempts." >&2
  exit 1
)

# sha256sum can take minutes on the installer, payload and server ISO.
# Replace the manifest only after every input has been hashed successfully.
beagle_write_sha256sums() (
  set -e
  local output="$1" temporary
  shift
  [[ $# -gt 0 ]] || return 1
  temporary="$(mktemp -- "$(dirname -- "$output")/.beagle-sums.XXXXXXXX")" || return 1
  trap 'rm -f -- "$temporary"' EXIT
  sha256sum "$@" > "$temporary" || exit $?
  chmod 0644 "$temporary" || exit $?
  mv -fT -- "$temporary" "$output"
)
