#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source_dir=${BEAGLE_PUBLIC_SITE_DIR:-$root/public-site}
target=${BEAGLE_PUBLIC_SITE_TARGET:?Set the Beagle website SSH destination}
version=$(tr -d '[:space:]' < "$root/VERSION")
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

# Keep repository administration, infrastructure and update artifacts out of Express.
rsync -a --exclude='/.git*' --exclude='/.github/' --exclude='/deploy/' \
  --exclude='/beagle-updates/' "$source_dir/" "$stage/"
python3 "$root/scripts/render-site-templates.py" "$stage" "v$version" \
  "https://github.com/meinzeug/beagle-os/releases/tag/v$version" \
  "${BEAGLE_PUBLIC_UPDATE_BASE_URL:-https://beagle-os.com/beagle-updates}"
python3 "$root/scripts/send-public-generation.py" site "$stage" "$version" "$target"
