"""Proof that a failed health gate stops the rollout before the next host (issue #34).

Reads the records of a dry run made with patch_inject_gate_failure=<host> and checks:
  - every host before the failing one finished ok,
  - the failing host is recorded as failed with the injected reason,
  - no host after it was touched (no record at all).
Usage: gate_test.py <record dir> <failing host>   (exit 0 = proven); prints a markdown report.
"""
import json
import pathlib
import sys

ORDER = ["hq-lnx01", "br-cl01", "br-dc01", "hq-fs01", "hq-dc01"]  # inventory ring order


def main(run_dir: pathlib.Path, bad: str) -> int:
    recs = {p.stem: json.loads(p.read_text()) for p in run_dir.glob("*.json")}
    i = ORDER.index(bad)
    checks = []
    for h in ORDER[:i]:
        checks.append((f"{h} (before {bad}) patched and gated ok",
                       recs.get(h, {}).get("status") == "ok", recs.get(h, {}).get("status", "no record")))
    r = recs.get(bad, {})
    checks.append((f"{bad} recorded as failed by the injected gate failure",
                   r.get("status") == "failed" and "injected" in r.get("error", ""), r.get("error", "no record")[:90]))
    for h in ORDER[i + 1:]:
        checks.append((f"{h} (after {bad}) never touched", h not in recs, "no record" if h not in recs else "TOUCHED"))
    checks.append(("dry run: nothing installed anywhere",
                   all(x["dry_run"] and not x["installed"] for x in recs.values()), f"{len(recs)} records"))
    ok = all(c[1] for c in checks)
    print(f"# Patch gate test ({run_dir.name})\n")
    print("`scripts/patch-gate-test.sh`: a dry run of the whole rollout with a health-gate failure injected on "
          f"`{bad}` (ring 2). The rollout must stop there: the pilot ring done, nothing after it touched.\n")
    print("| Check | Result | Detail |\n| --- | --- | --- |")
    for name, passed, detail in checks:
        print(f"| {name} | {'PASS' if passed else 'FAIL'} | {str(detail).replace('|', '/')} |")
    print(f"\n{sum(c[1] for c in checks)}/{len(checks)} passed.")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(pathlib.Path(sys.argv[1]), sys.argv[2]))
