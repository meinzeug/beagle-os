#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COLLECTOR="${BEAGLE_R1_EVIDENCE_COLLECTOR:-$ROOT_DIR/scripts/ops/collect-r1-clean-install-evidence.sh}"
HOST="${1:-}"
EXPECTED_VERSION="${2:-${BEAGLE_R1_EXPECTED_VERSION:-}}"

usage() {
  cat >&2 <<'EOF'
Usage: scripts/test-r1-clean-install-evidence.sh <host> [expected_version]

Runs the R1 clean-install evidence collector and enforces acceptance conditions:
  - ssh_exit_code == 0
  - check_beagle_host_ok == true
  - remote_version present
  - if expected_version is provided: remote_version == expected_version
EOF
  exit 64
}

if [[ -z "$HOST" ]]; then
  usage
fi

if [[ ! -x "$COLLECTOR" ]]; then
  echo "[ERROR] Collector not executable: $COLLECTOR" >&2
  exit 66
fi

result_path=$(mktemp)
trap 'rm -f -- "$result_path"' EXIT
collector_rc=0
BEAGLE_R1_RESULT_PATH_FILE="$result_path" "$COLLECTOR" "$HOST" || collector_rc=$?
latest_json=$(cat "$result_path")

# Existing custom collectors may only publish the timestamped artifact.
if [[ -z "$latest_json" && -n "${BEAGLE_R1_EVIDENCE_COLLECTOR:-}" ]]; then
  out_dir=${BEAGLE_R1_EVIDENCE_DIR:-$ROOT_DIR/docs/runbooks/evidence/r1-clean-install}
  safe_host=$(printf '%s' "$HOST" | tr -c '[:alnum:]._:-' '_')
  if [[ -d "$out_dir" ]]; then
    mapfile -d '' -t candidates < <(find "$out_dir" -maxdepth 1 -type f -newer "$result_path" -name "*_${safe_host}.json" -print0)
    if (( ${#candidates[@]} == 1 )); then latest_json=${candidates[0]}; fi
  fi
fi

if [[ ! -f "$latest_json" ]]; then
  echo "[ERROR] No evidence json found for host: $HOST" >&2
  exit 2
fi

python3 - "$latest_json" "$EXPECTED_VERSION" <<'PY'
import json
import sys
from pathlib import Path

payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
expected = (sys.argv[2] or "").strip()

errors: list[str] = []
ssh_exit = int(payload.get("ssh_exit_code", 1))
ok = bool(payload.get("check_beagle_host_ok"))
remote_version = str(payload.get("remote_version", "")).strip()

if ssh_exit != 0:
    errors.append(f"ssh_exit_code={ssh_exit}")
if not ok:
    errors.append("check_beagle_host_ok=false")
if not remote_version or remote_version == "missing":
    errors.append("remote_version missing")
if expected and remote_version != expected:
    errors.append(f"remote_version={remote_version} expected={expected}")

if errors:
    print("FAIL " + "; ".join(errors))
    raise SystemExit(1)

print(f"PASS host={payload.get('target_host')} remote_version={remote_version}")
PY

if [[ "$collector_rc" -ne 0 ]]; then
  echo "[ERROR] Collector exited non-zero before acceptance checks passed (rc=$collector_rc)." >&2
  exit "$collector_rc"
fi

echo "[OK] R1 clean-install evidence acceptance passed: $latest_json"
