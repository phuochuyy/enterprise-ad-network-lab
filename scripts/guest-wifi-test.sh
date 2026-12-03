#!/usr/bin/env bash
# Guest Wi-Fi test (#41): a probe on the guest VLAN of hq-fw01 through DHCP, the captive portal and a
# voucher's whole life, plus an unshaped company client as the bandwidth reference. Creates only
# those two probes (terraform/envs/fw-test) and destroys them afterwards. Needs Internet access
# from the lab. About 10 minutes (the test voucher must expire).
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML
REPORT="${REPORT:-${ROOT}/docs/network/guest-wifi-test-report.md}"
TARGETS=(-target='module.probe["hq-gst"]' -target='module.probe["hq-usr"]')

tf() { TF_ENV=fw-test "${ROOT}/scripts/tf.sh" "$@"; }
cleanup() {
  if [[ "${KEEP:-0}" == "1" ]]; then
    echo "KEEP=1: probes left running (destroy with: TF_ENV=fw-test scripts/tf.sh destroy)"
  else
    echo "--- destroying the probes"
    tf destroy -auto-approve -input=false -no-color "${TARGETS[@]}" >/dev/null
  fi
}
trap cleanup EXIT

echo "--- creating the guest and the reference probe"
tf init -input=false -no-color >/dev/null
# Stop on a failed apply: piped into grep, a failure went unnoticed and the test waited for probes
# that were never created (a clone left over by an interrupted run: "resource already exists").
apply_log="$(mktemp)"
if ! tf apply -auto-approve -input=false -no-color "${TARGETS[@]}" >"${apply_log}" 2>&1; then
  tail -n 40 "${apply_log}" >&2
  rm -f "${apply_log}"
  echo "terraform apply failed: fix the probes before testing (a leftover VM in the probe range?)" >&2
  exit 1
fi
grep -E '^(Apply complete|Plan:)' "${apply_log}" || true
rm -f "${apply_log}"

"${PY}" -I "${ROOT}/tests/firewall/guest.py" "${ROOT}/tests/firewall/policy.yml" "${REPORT}"
