#!/usr/bin/env bash
# Joiner/leaver test (#44): onboarding and offboarding scripts end to end on the live lab, with a
# real first logon of the new user on br-cl01 and the leaver's logon refused afterwards.
# Needs the ad-lab profile (DCs, hq-fs01, br-cl01, printers). About 10 minutes; br-cl01 reboots.
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
REPORT="${REPORT:-${ROOT}/docs/identity/joiner-leaver-test-report.md}"

mkdir -p "$(dirname "${REPORT}")"
"${PY}" -I "${ROOT}/tests/identity/joiner_leaver.py" "${REPORT}"
