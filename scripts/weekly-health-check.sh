#!/usr/bin/env bash
# Weekly health check (#43): the evidence for the weekly checklist of
# docs/operations/maintenance-plan.md, read from the machines (read-only). Writes the report and
# appends a row to the history. Exit code 1 if a check FAILs. Hosts not running in the current lab
# profile are SKIP. About 5 minutes.
# --prove-detection: show that an unexpected Domain Admin makes it FAIL (probe added, then removed).
set -euo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
PY="${HOME}/.local/share/pipx/venvs/ansible-core/bin/python" # has PyYAML and pywinrm
REPORT="${REPORT:-${ROOT}/docs/operations/weekly-health-report.md}"
HISTORY="${HISTORY:-${ROOT}/docs/operations/health-history.md}"

if [[ "${1:-}" == "--prove-detection" ]]; then
  # A disabled probe account in Domain Admins must make the check FAIL (tests/operations/detection.py).
  exec "${PY}" -I "${ROOT}/tests/operations/detection.py" "${ROOT}/docs/operations/health-detection-report.md"
fi
"${PY}" -I "${ROOT}/scripts/operations/weekly_health.py" "${REPORT}" "${HISTORY}"
