#!/usr/bin/env bash
# Run every lab test in dependency order and regenerate their reports - the release check.
# Takes about 40 min; dhcp-failover-test shuts each DC down in turn (disruptive). Drills are
# separate (scripts/drill.sh). Exit code: number of failed suites (the memory guardrail counts
# as one).
#
# Needs the ad-lab VMs running (hyperv-ha-dr-lab: scripts/lab-profile.sh ad-lab). The suites
# create up to 7 probe VMs of 512 MB, so the run first checks that they fit the host memory
# budget, then records host memory throughout into docs/capacity/test-all.md (ADR-0006).
#
# Usage: scripts/test-all.sh 2>&1 | tee test-all.log
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
SUITES=(fw-policy-test dhcp-failover-test fs-access-test gpo-logon-test linux-join-test)
LAB_MEM="${ROOT}/scripts/host/lab-mem.py"
PROBES_MB=$((7 * 512)) # the largest probe set: fw-policy-test (tests/firewall/policy.yml)
STATE_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/lab"
failed=0
start=$(date +%s)

echo "=== lab test suite at $(git -C "${ROOT}" rev-parse --short HEAD) - $(date -Is)"
running=$(curl -sfk -H "Authorization: PVEAPIToken=$(jq -er '."full-tokenid" + "=" + .value' \
  "${TOKEN_FILE:-${HOME}/.config/pve/terraform-token.json}")" \
  https://127.0.0.1:8006/api2/json/nodes/pve/qemu | jq -r '[.data[] | select(.status == "running") | .vmid] | join(" ")')
"${LAB_MEM}" preflight --want "${running}" --extra-mb "${PROBES_MB}" || {
  echo "=== memory preflight: the probes would not fit; stop other VMs first" >&2
  exit 1
}
mkdir -p "${STATE_DIR}" "${ROOT}/docs/capacity"
mem_log="${STATE_DIR}/ad-lab-test-all-$(date +%Y%m%d-%H%M).jsonl"
"${LAB_MEM}" watch --out "${mem_log}" &
watch_pid=$!
trap 'kill -INT "${watch_pid}" 2>/dev/null' EXIT
for s in "${SUITES[@]}"; do
  echo "=== ${s}"
  echo "=== memory pressure: $("${LAB_MEM}" pressure)"
  t=$(date +%s)
  if "${ROOT}/scripts/${s}.sh"; then
    echo "=== ${s}: PASS in $(($(date +%s) - t)) s"
  else
    echo "=== ${s}: FAIL in $(($(date +%s) - t)) s"
    failed=$((failed + 1))
  fi
done
kill -INT "${watch_pid}" && wait "${watch_pid}"
if "${LAB_MEM}" report "${mem_log}" --title "Host memory during the release check" \
  >"${ROOT}/docs/capacity/test-all.md"; then
  echo "=== memory guardrail: PASS (docs/capacity/test-all.md)"
else
  echo "=== memory guardrail: FAIL (docs/capacity/test-all.md)"
  failed=$((failed + 1))
fi
echo "=== ${#SUITES[@]} suites, ${failed} failed, $((($(date +%s) - start) / 60)) min"
exit "${failed}"
