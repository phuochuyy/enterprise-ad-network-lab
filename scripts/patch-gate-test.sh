#!/usr/bin/env bash
# Prove that a failed health gate stops a patch rollout (issue #34): a dry run (nothing installed)
# of every ring with a gate failure injected on br-dc01, then tests/patching/gate_test.py checks
# the records -> docs/patching/gate-test-report.md. About 10 min; needs the ad-lab profile.
set -uo pipefail
ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
BAD="${BAD:-br-dc01}"
before=$(ls "${ROOT}/ansible/build/patching" 2>/dev/null)
REPORT=/dev/null "${ROOT}/scripts/patch.sh" -e patch_dry_run=true -e "patch_inject_gate_failure=${BAD}"
rc=$?
run=$(comm -13 <(echo "${before}") <(ls "${ROOT}/ansible/build/patching") | tail -1)
[[ ${rc} -ne 0 ]] || echo "=== unexpected: the playbook succeeded despite the injected failure"
python3 -I "${ROOT}/tests/patching/gate_test.py" "${ROOT}/ansible/build/patching/${run}" "${BAD}" \
  >"${ROOT}/docs/patching/gate-test-report.md"
t=$?
tail -2 "${ROOT}/docs/patching/gate-test-report.md"
[[ ${rc} -ne 0 && ${t} -eq 0 ]]
