#!/usr/bin/env bash
# Run every lab test and drill in dependency order and regenerate their reports - the release
# check. Disruptive: dhcp-failover-test shuts each DC down in turn, and the drills cut the tunnel,
# the main Internet line, a printer and hq-dc01 (last, the most disruptive). Exit code: number of
# failed suites (the memory guardrail counts as one).
#
# Needs the ad-lab VMs running (hyperv-ha-dr-lab: scripts/lab-profile.sh ad-lab). The suites
# create up to 12 probe VMs of 512 MB, so the run first checks that they fit the host memory
# budget, then records host memory throughout into docs/capacity/test-all.md (ADR-0006).
#
# Usage: scripts/test-all.sh 2>&1 | tee test-all.log
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
# Each entry is a command under scripts/ with its arguments.
SUITES=(
  fw-policy-test.sh guest-wifi-test.sh dhcp-failover-test.sh fs-access-test.sh gpo-logon-test.sh
  linux-join-test.sh hardening-test.sh "ansible.sh playbooks/compliance.yml" patch-gate-test.sh
  software-test.sh joiner-leaver-test.sh weekly-health-check.sh "weekly-health-check.sh --prove-detection"
  "drill.sh vpn-down" "drill.sh wan-failover" "drill.sh printer-offline" "drill.sh dc-failure"
)
LAB_MEM="${ROOT}/scripts/host/lab-mem.py"
PROBES_MB=$((12 * 512)) # the largest probe set: fw-policy-test (tests/firewall/policy.yml)
# At most 3 clones at a time: 12 parallel clones timed out on the local-lvm storage lock while the
# host was swapping, and a half-made clone outside the Terraform state broke the next run.
export TF_CLI_ARGS_apply="${TF_CLI_ARGS_apply:--parallelism=3}"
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
# Swap is sticky (docs/host/memory.md): a run that starts with swap in use starts near the
# guardrail. The first v1.1.0 release check began with zram full of old pages, so all of its
# swapping went to disk (53 % peak, FAIL). Start clean: switch the profile off and back. The host's
# own processes keep about 1 GB in zram even with every guest off, so zram may be half full.
read -r disk_used_mb zram_pct < <(awk 'NR > 1 { if ($1 ~ /zram/) { zs += $3; zu += $4 } else { du += $4 } }
  END { printf "%d %d\n", du / 1024, zs ? 100 * zu / zs : 0 }' /proc/swaps)
if ((disk_used_mb > 512 || zram_pct > 50)); then
  echo "=== swap: ${disk_used_mb} MB on disk, zram ${zram_pct} % full; start clean" \
    "(lab-profile.sh off, then ad-lab)" >&2
  exit 1
fi
mkdir -p "${STATE_DIR}" "${ROOT}/docs/capacity"
mem_log="${STATE_DIR}/ad-lab-test-all-$(date +%Y%m%d-%H%M).jsonl"
"${LAB_MEM}" watch --out "${mem_log}" &
watch_pid=$!
trap 'kill -INT "${watch_pid}" 2>/dev/null' EXIT
for s in "${SUITES[@]}"; do
  read -ra cmd <<<"${s}"
  echo "=== ${s}"
  echo "=== memory pressure: $("${LAB_MEM}" pressure)"
  t=$(date +%s)
  if "${ROOT}/scripts/${cmd[0]}" "${cmd[@]:1}"; then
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
