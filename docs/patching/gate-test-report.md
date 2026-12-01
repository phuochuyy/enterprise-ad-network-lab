# Patch gate test (20261201-1810)

`scripts/patch-gate-test.sh`: a dry run of the whole rollout with a health-gate failure injected on `br-dc01` (ring 2). The rollout must stop there: the pilot ring done, nothing after it touched.

| Check | Result | Detail |
| --- | --- | --- |
| hq-lnx01 (before br-dc01) patched and gated ok | PASS | ok |
| br-cl01 (before br-dc01) patched and gated ok | PASS | ok |
| br-dc01 recorded as failed by the injected gate failure | PASS | injected gate failure on br-dc01 (patch_inject_gate_failure) |
| hq-fs01 (after br-dc01) never touched | PASS | no record |
| hq-dc01 (after br-dc01) never touched | PASS | no record |
| dry run: nothing installed anywhere | PASS | 3 records |

6/6 passed.
