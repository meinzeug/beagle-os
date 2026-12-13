#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
source "$root/scripts/public-deployment-environment.sh"
source_dir=${BEAGLE_PUBLIC_SITE_DIR:-$root/public-site}
target=${BEAGLE_PUBLIC_SITE_TARGET:?Set the Beagle website SSH destination}
version=$(python3 "$root/scripts/read-public-stable-version.py")
if [[ -n "${BEAGLE_PUBLIC_SITE_EXPECT_VERSION:-}" && "$version" != "${BEAGLE_PUBLIC_SITE_EXPECT_VERSION#v}" ]]; then
  echo "Website publication refused: requested version differs from the active Stable downloads" >&2
  exit 1
fi
stage=$(mktemp -d)
checkout=
trap 'rm -rf "$stage"; if [[ -n "$checkout" ]]; then rm -rf "$checkout"; fi' EXIT
if [[ ! -d "$source_dir" && -z "${BEAGLE_PUBLIC_SITE_DIR:-}" ]]; then
  checkout=$(mktemp -d)
  gh repo clone meinzeug/beagle-os.com "$checkout" -- --depth 1 --quiet
  source_dir=$checkout
fi

# Keep repository administration, infrastructure and update artifacts out of Express.
rsync -a --exclude='/.git*' --exclude='/.github/' --exclude='/deploy/' \
  --exclude='/beagle-updates/' "$source_dir/" "$stage/"
python3 "$root/scripts/render-site-templates.py" "$stage" "v$version" \
  "https://github.com/meinzeug/beagle-os/releases/tag/v$version" \
  "${BEAGLE_PUBLIC_UPDATE_BASE_URL:-https://beagle-os.com/beagle-updates}"
python3 "$root/scripts/send-public-generation.py" site "$stage" "$version" "$target"
