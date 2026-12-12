#!/usr/bin/env bash
# Package the same host source tree for the live ISO and installimage.
set -euo pipefail

root="$(cd "$1" && pwd)"
archive="$(realpath -m "$2")"
files=(assets/branding/beagle-cyberpunk-wallpaper.png
       beagle-kiosk beagle-host beagle-os core docs extension providers scripts third_party
       server-installer thin-client-assistant website README.md LICENSE CHANGELOG.md VERSION .gitignore)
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
tar -czf "$archive" --exclude='AGENTS.md' "${files[@]}"
