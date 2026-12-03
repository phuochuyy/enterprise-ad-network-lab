# Host memory: overcommit by design

The lab host has 23.8 GB of RAM and 8 GB of disk swap. Both companion repos together allocate
29 GB to their guests. The lab therefore **overcommits on purpose**. The rules on this page decide
how far it may go, what gives way first, and how every run proves it stayed inside the limits.
The decision record is [ADR-0006](../adr/0006-memory-overcommit.md).

## Budget

```text
guest budget = MemTotal - host reserve + 50% of disk swap + zram credit
             = 23806    - 2048         + 4095            + 2047        = 27900 MB
zram credit  = zram size x (1 - 1/2.0)   (2.0 = conservative ratio; 2.8 measured, ADR-0006)
```

- The **host reserve** (2 GB) is for the Proxmox daemons, the desktop and the admin tools.
- **Disk swap counts only half.** The other half is headroom for the unexpected.
- **zram counts at a conservative ratio.** The A/B test measured 2.8:1, and the budget assumes 2:1.
- **KSM is a bonus.** It is measured on every run but not budgeted (6.7-8 GB measured), because its
  savings depend on what the guests are doing.

A VM's **floor** is the least the host can squeeze it to: its ballooning minimum, or all of its
RAM when ballooning is off. A set of VMs may run only if the sum of their floors fits the budget.

```console
$ scripts/host/lab-mem.py preflight --want "101 102 201 202 211 221 231 301 302 311 321 322"
...
allocated 29696 MB (1.25x RAM), floor 29696 MB, budget 25853 MB, headroom -3843 MB
REFUSED: the floor exceeds the memory budget by 3843 MB (docs/host/memory.md)
```

That output was measured before ballooning was enabled. The floors below brought it to 26112 MB,
still 259 MB over budget. Right-sizing then closed the gap from measurements, not guesses:
hq-dc01 went from 2560 to 2048 MB, the same as br-dc01, with a measured commit of about 1.4 GB.
All 12 VMs then had a floor of 25600 MB. Since the A/B test, hq-bkp01 keeps all of its RAM, which
puts the floor at **26624 MB** (allocated 29184 MB, 1.23x RAM). With the zram credit, the budget is
27900 MB, so all 12 VMs fit with 1276 MB to spare. Under that profile the measured peak disk swap
was 30.3%.

## Who balloons

| VM | RAM | Floor | Why |
| --- | --- | --- | --- |
| hq-fw01, br-fw01 | 1024 | 1024 (off) | Tier 0 network path; FreeBSD balloon support is not worth the risk |
| hq-dc01, br-dc01 | 2048 each | off | Tier 0; LSASS and the DIT cache should stay in RAM. Equal, so either DC can carry the domain alone |
| hq-fs01 | 2048 | 1536 | Member server; 1024 was measured too low (see below) |
| hq-lnx01 | 1024 | 512 | Ubuntu member server, idles at about 300 MB |
| br-cl01 | 3072 | 2048 | Windows 11 client: logon tests page heavily below 2 GB |
| hq-hv01/02 (companion) | 4096 | off | Nested hypervisors: Hyper-V cannot react to a balloon |
| hq-san01 (companion) | 1024 | off | iSCSI target for the cluster's CSV |
| hq-bkp01 (companion) | 6144 | 6144 (off) | Veeam commits up to 7.9 GB during jobs: at a 5 GB floor it starved a job for 15 min (ADR-0006 A/B) |
| hq-bkr01 (companion) | 1536 | 1024 | Hardened repository, Veeam transport only |

**A floor is a comfortable minimum, not a survival minimum.** Proxmox's auto-ballooning shrinks
VMs toward their floor whenever the host is above 80% RAM use. An overcommitted host is above
80% all the time, so balloonable VMs **live at their floor**.

This was measured on 2026-12-01 on hq-fs01 under the `backup` profile:

- **Floor 1024 MB:** pinned at 1024 MB within 15 s of boot, with 130-180 MB free in the guest and
  about 40 major page faults per second while idle.
- **Floor 1536 MB:** about 550 MB free and a few faults per second.

Changing a floor makes the bpg provider reboot the VM, so plan it like a maintenance.

## Power state is not configuration

`started` in module `pve-vm` applies only at creation (`ignore_changes`). Which VMs run is
decided by the RAM profiles (`scripts/lab-profile.sh` in `hyperv-ha-dr-lab`). Without this, a
`terraform apply` "fixes" every VM a profile stopped by starting it, and pushes the host over
budget.

## Telemetry and guardrails

`scripts/host/lab-mem.py` only reads (`/proc` and the API token):

| Command | Use |
| --- | --- |
| `budget` | The numbers above, from the live host |
| `preflight --want IDS [--managed IDS] [--extra-mb N]` | Called by `lab-profile.sh` before a switch, and by `test-all.sh` with its 6 GB of probes (12 × 512 MB). Exit 2 refuses |
| `watch --out run.jsonl` | One sample every 10 s: MemAvailable, swap, zram, KSM, PSI, swap in/out, and each VM's balloon and RSS |
| `report run.jsonl` | Markdown summary. Exit 1 if peak swap > 50% or PSI full avg10 >= 10% |
| `pressure` | `none` or `present`; tests that measure timings record it next to the RTO |

- **Capacity runs and timing runs are kept apart.** A failover or restore time measured while the
  host swaps measures the laptop, not the design. Timing suites therefore record `pressure`, and
  the `full` profile (every VM) is used for health checks and capacity evidence only.
- **Swap is sticky.** Pages swapped out stay in swap until they are touched or the VM stops. A run
  that starts with 3.8 GB already in swap starts near the guardrail. Switch the profile to `off`
  and back to start clean. `test-all.sh` refuses to start with more than 512 MB of disk swap in use
  or zram more than half full: the first v1.1.0 release check began with zram full of old pages,
  and its disk swap peaked at 53 %. With every guest off, the host's own processes still keep
  about 1 GB in zram.

## Host configuration (root, once)

The files are in `scripts/host/memory/`. zram is part of the baseline: the A/B test in ADR-0006
halved the swap that reaches the disk (63.8% -> 30.3% under the 12-VM profile).

```bash
sudo install -m 0644 scripts/host/memory/ksmtuned.conf /etc/ksmtuned.conf
sudo systemctl restart ksmtuned

sudo apt install -y systemd-zram-generator
sudo install -m 0644 scripts/host/memory/zram-generator.conf /etc/systemd/zram-generator.conf
sudo systemctl daemon-reload && sudo systemctl start systemd-zram-setup@zram0.service
sudo install -m 0644 scripts/host/memory/99-lab-memory.conf /etc/sysctl.d/99-lab-memory.conf
sudo sysctl --system
```

Check the result with `cat /proc/swaps`: `/dev/zram0` should be there with priority 100, ahead of
the disk swap at -1.

To roll back:

```bash
sudo swapoff /dev/zram0
sudo rm /etc/systemd/zram-generator.conf /etc/sysctl.d/99-lab-memory.conf
sudo sysctl -w vm.swappiness=60 vm.page-cluster=3
```
