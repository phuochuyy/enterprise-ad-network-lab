#!/usr/bin/env bash
# Run every lab test in dependency order and regenerate their reports - the release check.
# Takes about 40 min; dhcp-failover-test shuts each DC down in turn (disruptive). Drills are
# separate (scripts/drill.sh). Exit code: number of failed suites.
#
# Usage: scripts/test-all.sh 2>&1 | tee test-all.log
set -uo pipefail

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
SUITES=(fw-policy-test dhcp-failover-test fs-access-test gpo-logon-test linux-join-test)
failed=0
start=$(date +%s)

echo "=== lab test suite at $(git -C "${ROOT}" rev-parse --short HEAD) - $(date -Is)"
for s in "${SUITES[@]}"; do
  echo "=== ${s}"
  t=$(date +%s)
  if "${ROOT}/scripts/${s}.sh"; then
    echo "=== ${s}: PASS in $(($(date +%s) - t)) s"
  else
    echo "=== ${s}: FAIL in $(($(date +%s) - t)) s"
    failed=$((failed + 1))
  fi
done
echo "=== ${#SUITES[@]} suites, ${failed} failed, $((($(date +%s) - start) / 60)) min"
exit "${failed}"
