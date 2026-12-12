# Optional settings for a trusted local checkout. CI supplies its own values.
beagle_checkout=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
beagle_setting() { git -C "$beagle_checkout" config --local --get "beagle.$1" || true; }
beagle_host=$(beagle_setting deployHost)
if [[ -n "$beagle_host" ]]; then
  export BEAGLE_PUBLIC_SITE_TARGET="${BEAGLE_PUBLIC_SITE_TARGET:-$beagle_host:site}"
  export BEAGLE_PUBLIC_UPDATE_TARGET="${BEAGLE_PUBLIC_UPDATE_TARGET:-$beagle_host:updates}"
  export BEAGLE_PUBLIC_SSH_TARGET="${BEAGLE_PUBLIC_SSH_TARGET:-$beagle_host}"
  export BEAGLE_SSH_KEY_FILE="${BEAGLE_SSH_KEY_FILE:-$(beagle_setting deployIdentity)}"
  export BEAGLE_SSH_KNOWN_HOSTS_FILE="${BEAGLE_SSH_KNOWN_HOSTS_FILE:-$(beagle_setting deployKnownHosts)}"
fi
unset beagle_checkout beagle_host
unset -f beagle_setting
