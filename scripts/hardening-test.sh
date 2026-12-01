#!/usr/bin/env bash
# AD hardening test (issue #33): Recycle Bin restore, Tier 0 model (Protected Users, PSO, deny
# logon on lower tiers), Windows LAPS (rotation, delegated read) and the advanced audit policy,
# proven on the live lab; writes docs/hardening/test-report.md. Run playbooks/hardening.yml first.
#
# Usage: scripts/hardening-test.sh
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
REPORT="${REPORT:-${ROOT}/docs/hardening/test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/hardening/run.py" "${ROOT}/tests/hardening/hosts.yml" \
  "${ROOT}/ansible/inventory/group_vars/domain_controllers.yml" "${REPORT}"
