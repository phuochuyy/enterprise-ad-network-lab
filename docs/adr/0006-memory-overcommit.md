# ADR-0006: Memory overcommit by design

- Status: Accepted (zram A/B measured 2026-12-01)
- Date: 2026-12-01

## Context

The host has 23.8 GB of RAM and 8 GB of disk swap. Repo 1 allocates 12.5 GB to its guests. The
companion repo `hyperv-ha-dr-lab` allocates up to 22.5 GB in its `backup` profile, and together
the two repos allocate 29 GB. Before this ADR, the `backup` profile already ran at 0.95x RAM:

- 3.9 GB of swap was used;
- Committed_AS was 33.5 GB;
- KSM was saving 3.1 GB.

Nothing designed, bounded or measured this: it worked by luck. Every guest had `balloon=0`, and
a `terraform apply` started any VM a profile had stopped (issue #32).

## Decision

1. **Budget.** Guests may use `MemTotal - 2 GB + 50% of disk swap`.
   - Admission is checked on the sum of the VMs' floors, by `lab-mem.py preflight`, before a
     profile starts.
   - At run time, `lab-mem.py report` fails a run whose peak swap exceeds 50%, or whose PSI full
     avg10 reaches 10%.
2. **Balloon only what is not Tier 0.**
   - Firewalls, DCs, the nested Hyper-V nodes and the iSCSI target keep fixed RAM.
   - Member servers, clients, Linux members and the backup server balloon, with a floor set from
     measurements.
   - A floor is the RAM a VM needs to work well, because auto-ballooning holds VMs at their floor
     whenever the host is above 80%.
   - bpg 0.124 does not expose `shares`, the auto-balloon weight. That is acceptable: with Tier 0
     excluded, equal weights are fine.
3. **Power state belongs to the profiles.**
   - `pve-vm` ignores changes to `started` after creation.
   - Module version 1.2.0 (commit `43d6db5`).
4. **KSM starts earlier.** ksmtuned merges below 40% free instead of 20%, with a higher scan
   ceiling. The guests are clones of a few templates.
5. **zram in front of disk swap: kept, after an A/B test (below).**
   - Configuration B: 4 GB zram with zstd at priority 100, `vm.swappiness=100` and
     `vm.page-cluster=0`.
   - Configuration A: disk swap only, with the defaults.
   - Workload: the same profile switch from `off`, followed by the same test suite.
   - Compared on: workload duration, peak swap, MB swapped in, PSI some and full, and the measured
     RTO.
   - zram was to be kept only if B was not worse on any of these and better on PSI or swap-in.
     It was not: PSI rose. It is kept anyway, for the reason given below the results.
6. **Timing evidence is taken without pressure.** Suites that measure RTO or failover record
   `lab-mem.py pressure`. The all-VM `full` profile proves capacity; it does not produce timings.

## A/B result

Both runs used the `full` profile (12 VMs, 29.2 GB allocated, 1.23x RAM). Each started from a cold
lab and ran the same workload: the cluster report, then the backup and restore test. Reports:
`hyperv-ha-dr-lab/docs/capacity/ab-disk.md` (A) and `ab-zram.md` (B).

| | A: disk swap only | B: zram 4 GB zstd + disk |
| --- | --- | --- |
| Peak swap **on disk** (guardrail <= 50%) | 5225 MB, 63.8%, **FAIL** | 2478 MB, 30.3%, **PASS** |
| Peak swap, all devices | 5225 MB | 6507 MB (zram held about 4 GB in 1 GB of RAM, ratio 2.8) |
| Max PSI memory full (avg10) | 2.4% | 5.4% |
| Lowest MemAvailable | 225 MB | 140 MB |
| Peak KSM savings | 6.7 GB | 8.0 GB |
| Boot storm (cold start to every service answering) | 915 s | 932 s |
| Workload | 12/12 | stalled: the post-restore backup job |

**What the numbers say:**

- zram halves what reaches the disk, and that is what makes the 12-VM profile fit the guardrail.
- It costs some stall time: PSI went from 2.4% to 5.4%, still far below the 10% limit. The extra
  stall is compression and decompression time.
- Boot storms are the same with and without zram.

**What the stall was:** the Veeam server, hq-bkp01, was squeezed to its 5 GB balloon floor while it
committed 7.9 GB during jobs. It took 314k major faults and starved one job thread for 15 min.
That is a floor that was set wrong, not zram. Run A passed with the same floor only because its
timing was luckier. The fix is that **hq-bkp01 no longer balloons**: the backup server is
critical whenever a job runs.

**A first attempt at run A** (`ab-disk-attempt1.md`) is kept as evidence. Its workload broke on
two lab defects that the capacity run itself surfaced, and both are fixed:

- the hardened repository's time-shift lock after 27 h powered off (hyperv-ha-dr-lab#29);
- a Dynamic Memory conversion bug on a role re-created by a restore.

**Decision:** zram stays. `vm.swappiness=100` and `vm.page-cluster=0` stay with it, because they
belong to the zram setup.

## Consequences

- More of the lab can run at once. The intended maximum is all VMs of both repos, after
  right-sizing.
- Balloonable VMs run slower under pressure. That is the trade, and it is visible in each report.
- Changing a floor reboots the VM (bpg), so it is planned like any other change.
- Swap occupancy is sticky. A capacity run starts from a clean profile switch.
