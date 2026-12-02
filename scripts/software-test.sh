#!/usr/bin/env bash
# Software deployment test (#40): playbooks/software.yml against br-cl01 - install, idempotence,
# drift (a retired package removed, then reinstalled), and the inventory's unapproved flag.
# Needs the ad-lab profile and Internet access from the client. About 15 minutes once installed.
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
REPORT="${REPORT:-${ROOT}/docs/clients/software-test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/clients/software.py" "${REPORT}"
