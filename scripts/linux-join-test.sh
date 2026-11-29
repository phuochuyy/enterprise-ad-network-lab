#!/usr/bin/env bash
# Linux domain join test: prove hq-lnx01's join, group-based logon and sudo, and Kerberos SSO
# with real SSH logons of domain users; write docs/linux/join-test-report.md.
# hq-lnx01 must exist and be configured (scripts/ansible.sh playbooks/linux.yml).
#
# Usage: scripts/linux-join-test.sh
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
REPORT="${REPORT:-${ROOT}/docs/linux/join-test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/linux/run.py" "${ROOT}/tests/linux/join.yml" "${REPORT}"
