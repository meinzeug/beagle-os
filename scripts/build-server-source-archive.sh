#!/usr/bin/env bash
# Package the same host source tree for the live ISO and installimage.
set -euo pipefail

# shellcheck source=lib/artifact_archive.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/artifact_archive.sh"

root="$(cd "$1" && pwd)"
archive="$(realpath -m "$2")"
files=("${beagle_source_entries[@]}")
stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT

cd "$root"
repo_git=(git -c "safe.directory=$root" -C "$root")
# Release workflows write the intended package version before bundling.
# An archive built from other local edits has no exact Git revision.
if [[ "$("${repo_git[@]}" rev-parse --show-toplevel 2>/dev/null || true)" == "$root" ]] &&
   changes="$("${repo_git[@]}" status --porcelain -- "${files[@]}" ':(exclude)VERSION')" &&
   [[ -z "$changes" ]]; then
  "${repo_git[@]}" rev-parse --verify 'HEAD^{commit}' > "$stage/.beagle-source-commit"
  files+=(-C "$stage" .beagle-source-commit)
fi
# Checkouts may have private permissions. Installed services must be able to
# read these sources regardless of the build user's umask or numeric UID.
tar --numeric-owner --owner=0 --group=0 --mode='u+rwX,go+rX,go-w' \
  -czf "$archive" "${beagle_source_exclusions[@]}" "${files[@]}"
