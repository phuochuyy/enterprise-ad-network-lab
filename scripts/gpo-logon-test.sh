#!/usr/bin/env bash
# GPO baseline test on br-cl01: computer baseline, password/lockout policy and one real
# interactive logon per test user with the drive maps read back; writes
# docs/gpo/logon-test-report.md. Reboots br-cl01 once per user (it must be running).
#
# Usage: scripts/gpo-logon-test.sh
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
REPORT="${REPORT:-${ROOT}/docs/gpo/logon-test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/gpo/run.py" "${ROOT}/tests/gpo/logon.yml" "${REPORT}"
