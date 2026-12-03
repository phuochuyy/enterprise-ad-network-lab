#!/usr/bin/env bash
# Runbook drill on the live lab: cause the failure, prove what keeps working and what detection
# shows, restore, measure the recovery; write docs/runbooks/drills/<scenario>.md.
# DISRUPTIVE for the duration (minutes): the failure is undone automatically, also on errors.
#
# Usage: scripts/drill.sh dc-failure|vpn-down|printer-offline|wan-failover
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
SCENARIO="${1:?usage: $0 dc-failure|vpn-down|printer-offline|wan-failover}"
REPORT="${REPORT:-${ROOT}/docs/runbooks/drills/${SCENARIO}.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/drills/run.py" "${SCENARIO}" "${REPORT}"
