#!/usr/bin/env bash
# Firewall policy test: create one probe VM per VLAN, prove every expected allow/deny of
# tests/firewall/policy.yml with real traffic, write docs/network/policy-test-report.md,
# destroy the probes.
#
# Usage: scripts/fw-policy-test.sh        KEEP=1 leaves the probes running for inspection
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML
REPORT="${REPORT:-${ROOT}/docs/network/policy-test-report.md}"

tf() { TF_ENV=fw-test "${ROOT}/scripts/tf.sh" "$@"; }
cleanup() {
  if [[ "${KEEP:-0}" == "1" ]]; then
    echo "KEEP=1: probes left running (destroy with: TF_ENV=fw-test scripts/tf.sh destroy)"
  else
    echo "--- destroying probes"
    tf destroy -auto-approve -input=false -no-color >/dev/null
  fi
}
trap cleanup EXIT

echo "--- rendering WireGuard client configs (probe rw)"
"${ROOT}/scripts/ansible.sh" playbooks/firewalls-render.yml >/dev/null

echo "--- creating probes"
tf init -input=false -no-color >/dev/null
# Stop on a failed apply: piped into grep, a failure went unnoticed and the test waited for probes
# that were never created (a clone left over by an interrupted run: "resource already exists").
apply_log="$(mktemp)"
if ! tf apply -auto-approve -input=false -no-color >"${apply_log}" 2>&1; then
  tail -n 40 "${apply_log}" >&2
  rm -f "${apply_log}"
  echo "terraform apply failed: fix the probes before testing (a leftover VM in the probe range?)" >&2
  exit 1
fi
grep -E '^(Apply complete|Plan:)' "${apply_log}" || true
rm -f "${apply_log}"

"${PY}" -I "${ROOT}/tests/firewall/run.py" "${ROOT}/tests/firewall/policy.yml" "${REPORT}"
