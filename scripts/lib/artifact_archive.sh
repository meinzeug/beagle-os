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
