#!/usr/bin/env bash
# Patch the lab ring by ring (ansible/playbooks/patch.yml, docs/patching/README.md) and write
# docs/patching/patch-report.md from the per-host records. Needs the ad-lab profile running (both
# DCs: the gates check replication and DHCP failover).
#
# Usage: scripts/patch.sh [ansible-playbook args]      e.g. scripts/patch.sh -e patch_dry_run=true
#   REPORT  where to write the report (default docs/patching/patch-report.md)
# Exit code: the playbook's.
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
RUN_ID="$(date +%Y%m%d-%H%M)"
REPORT="${REPORT:-${ROOT}/docs/patching/patch-report.md}"

echo "=== patch run ${RUN_ID} - $(date -Is)"
"${ROOT}/scripts/ansible.sh" playbooks/patch.yml -e "patch_run_id=${RUN_ID}" "$@"
rc=$?
mkdir -p "$(dirname "${REPORT}")"
python3 -I "${ROOT}/tests/patching/report.py" "${ROOT}/ansible/build/patching/${RUN_ID}" >"${REPORT}"
echo "=== patch run ${RUN_ID}: playbook exit ${rc} - report ${REPORT}"
exit "${rc}"
