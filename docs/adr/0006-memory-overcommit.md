# ADR-0006: Memory overcommit by design

- Status: Proposed. It becomes Accepted once the zram A/B result below is filled in.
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
   - Module tag `modules/pve-vm/v1.2.0`.
4. **KSM starts earlier.** ksmtuned merges below 40% free instead of 20%, with a higher scan
   ceiling. The guests are clones of a few templates.
5. **zram in front of disk swap: pending an A/B test.**
   - Configuration B: 4 GB zram with zstd at priority 100, `vm.swappiness=100` and
     `vm.page-cluster=0`.
   - Configuration A: disk swap only, with the defaults.
   - Workload: the same profile switch from `off`, followed by the same test suite.
   - Compared on: workload duration, peak swap, MB swapped in, PSI some and full, and the measured
     RTO.
   - zram is kept only if B is not worse on any of these and better on PSI or swap-in.
6. **Timing evidence is taken without pressure.** Suites that measure RTO or failover record
   `lab-mem.py pressure`. The all-VM `full` profile proves capacity; it does not produce timings.

## A/B result

To be filled in from `docs/capacity/` after the two runs.

## Consequences

- More of the lab can run at once. The intended maximum is all VMs of both repos, after
  right-sizing.
- Balloonable VMs run slower under pressure. That is the trade, and it is visible in each report.
- Changing a floor reboots the VM (bpg), so it is planned like any other change.
- Swap occupancy is sticky. A capacity run starts from a clean profile switch.
