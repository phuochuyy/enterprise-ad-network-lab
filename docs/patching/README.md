# Patch management

Windows and Linux are patched as code, in **rings**, one host at a time, with a **health gate**
before and after each host. A failure anywhere stops the rollout before the next host. Issue #34.

```bash
scripts/patch.sh                          # patch every ring -> docs/patching/patch-report.md
scripts/patch.sh -e patch_dry_run=true    # rehearse: gates and orchestration, nothing installed
scripts/patch-gate-test.sh                # prove a failed gate stops the rollout -> gate-test-report.md
```

Needs the `ad-lab` profile: both DCs must run, because the gates check replication and DHCP
failover.

## Rings

| Ring | Hosts | Why this order |
| --- | --- | --- |
| 1 pilot | hq-lnx01, br-cl01 | Low impact, and they exercise both OS families and a user endpoint first |
| 2 branch | br-dc01 | The first DC alone. HQ keeps the whole domain (all FSMO roles, DHCP failover partner) |
| 3 HQ | hq-fs01, then hq-dc01 | The file server, then the PDC last. br-dc01 is already patched and healthy |

The two DCs are never in the same ring, and `serial: 1` means at most one host is down at a time.
The domain therefore always has a DC, a DNS server and a DHCP server.

## Gates

Before and after every host, retried for up to `patch_gate_retries` x `patch_gate_delay`
(10 min): services, replication and failover need time to settle after a reboot.

| Check | Where |
| --- | --- |
| Role services running (`health_services` in group_vars) | The host |
| `realm list` is a Kerberos member and an AD account resolves | Linux hosts |
| `dcdiag /test:Advertising /test:Services` is clean | **Every DC, for every host** |
| `repadmin /showrepl`: no failing inbound link | Every DC |
| DHCP failover state `Normal` | Every DC |

The domain checks run for every host, members included. A member's patch cannot hide a domain
that broke meanwhile, and the rollout never continues onto a sick domain.

## Snapshots and rollback

| Host | Before patching | Rollback |
| --- | --- | --- |
| Member servers, clients, Linux | Proxmox snapshot `prepatch-<run>`; the guest agent freezes the file systems | Roll back to the snapshot |
| Domain controllers | **None** | Uninstall the update, or a non-authoritative restore from backup (`hyperv-ha-dr-lab`, DR drill `dc`) |

A DC is never reverted to a snapshot. That would bring back an older copy of the directory, a
**USN rollback**: its partners would ignore the changes it makes, because they have "already
seen" those update sequence numbers. The safe recovery of a DC is a restore that AD knows about.
The playbook deletes the snapshots once the whole rollout succeeded. After a failure it keeps
them, so the failed host can be rolled back.

## Records and reports

Each host writes `ansible/build/patching/<run>/<host>.json` as soon as it is done, ok or failed.
The record holds the version and boot time before and after, the updates installed, the snapshot,
the duration and the error. The records survive an aborted rollout. `tests/patching/report.py`
renders the run, and `tests/patching/gate_test.py` judges the gate test. Both have unit tests in
CI (`python-unit`).

## First run (2026-12-01)

| Host | Before | After | Time |
| --- | --- | --- | --- |
| hq-lnx01 | packages upgraded, rebooted (kernel 6.8.0-151) | no pending package | 31 s |
| br-dc01 | 20348.587 | 20348.2113 | 12 min 18 s |
| hq-fs01 | 20348.587 | 20348.2113 | 7 min 38 s |
| hq-dc01 | 20348.587 | 20348.2113 | 12 min 46 s |
| br-cl01 | 26100.9457 | 26100.9974 (2026-11 security update) | 37 min |

Reports: [patch-report.md](patch-report.md) (servers) and [patch-report-client.md](patch-report-client.md).

- **br-cl01 was patched in a separate run.** It was busy installing RSAT.
- **The first attempt stopped after hq-lnx01, as designed.** `--limit` also excluded the implicit localhost, so the record directory was never created. Records now create their own directory.
- **Known gap ([#47](https://github.com/phuochuyy/enterprise-ad-network-lab/issues/47)).**
  - Windows Update offers the Server 2022 evaluation hosts nothing after the 2023-11 LCU, although KB5126655 (20348.5761) exists.
  - Windows 11 on the same network gets current updates.

## Starting point

The Windows templates were built from the February 2023 media (build 20348.587) and had never
been patched. Windows LAPS needs the April 2023 cumulative update (20348.1668 or later), so this
pipeline runs before the AD hardening (#33).
