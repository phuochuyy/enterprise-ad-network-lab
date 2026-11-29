# RCA: the forest clock ran 42 minutes behind real time

| | |
| --- | --- |
| Date | 2026-11-30 |
| Severity | High: silent. Kerberos, replication and DHCP kept working, because every member followed the same wrong clock |
| Impact | hq-fw01, and through it hq-dc01 (PDC emulator) and every domain member, ran 42 min 44 s behind UTC. Log timestamps across the lab could not be compared with the host. In the companion repo (hyperv-ha-dr-lab), a hardened backup repository that follows this clock would expire its immutable restore points 42 min late, and the RPO of a restore drill would be measured against the wrong time |
| Status | Resolved. Root cause confirmed: the host suspended for 42.6 min. Suspend is masked on the host, the firewalls take time from the host's chrony, and the firewall role measures the clock and restarts ntpd when it is off |

## Timeline

All times are host time (UTC+7).

- **2026-11-29, companion repo issue #3.**
  - The Hyper-V nodes were found 42.7 min off hq-dc01.
  - The node role added a guardrail that resyncs the nodes to the PDC, so the nodes were moved to the wrong time.
  - It was read as drift on the new nodes: they were the only clocks compared, and both pointed at the DC.
- **2026-11-30 00:40.** The new hardened repository hq-bkr01 synchronised to hq-dc01 and reported an offset of **-42 min 44.2 s**.
- **The host is right:**
  - chrony is synchronised;
  - an SNTP query from the host to `pool.ntp.org` and `time.cloudflare.com` gives -0.6 s.
- **hq-dc01 follows `172.16.20.1`** (hq-fw01) at stratum 13, which is by design.
- **hq-fw01 is 42 min 44 s behind.** `ntpq -c rv` shows `sync_unspec, no_sys_peer`, stratum 12, refid `127.0.0.1`. ntpd was in **orphan mode** (`tos orphan 12`) and served its own free-running clock to the DC.
  - `ntpq -pn`:
    - the pool associations had reached nothing (`reach 0`);
    - the one resolved server had answered once in its last eight polls (`reach 100`), 62 min earlier, with an offset of +2564 s.
  - A one-off query from the firewall, `ntpdate -q -u time.cloudflare.com` from an unprivileged port, answered at once: offset **+2564.44 s**.
- **The firewall's clock was already wrong at boot.** Its own log shows ntpd starting at 15:50:21 firewall time. The host booted at 15:49, and the firewall VM started later than that.
  This first pointed at a boot-order hypothesis. It was wrong; see 01:17.
- **00:46.**
  - The fix is applied to both firewalls (`playbooks/firewalls.yml`).
  - Both selected `10.10.10.1` (`*`) within about 3 min and stepped.
  - hq-dc01 stepped on its next poll.
  - The Hyper-V nodes followed (`w32tm /resync`).
- **01:00:45. The host suspended again.**
  - The owner's desktop came back locked (light-locker `lock-on-suspend`).
  - The host journal shows `ACPI: PM: Preparing to enter system sleep state S3` and `System returned from sleep operation 'suspend'`.
- **01:17. Root cause measured.**
  - `/sys/power/suspend_stats/success` is **2** since the boot at 15:49.
  - `CLOCK_BOOTTIME - CLOCK_MONOTONIC` (time spent suspended) is **43.64 min**.
  - After the second suspend every VM was **61 s** behind. 43.64 min minus about 1 min for that suspend is the 42 min 44 s of the first.
  - The sleep targets are masked on the host.
- **01:18. ntpd does not fix it on its own.** On hq-fw01:
  - the selected peer `*10.10.10.1` showed **+60949 ms** in all eight filter samples;
  - ntpd had not stepped 18 min after the resume;
  - `pluginctl -s ntpd restart` (ntpd `-g`) stepped the clock within about 4 min (refid `.STEP.`).
- **02:14. The firewall role's fix is tested end to end on br-fw01:**
  - **Setup:** the clock was set 61 s back, measured at +61.95 s.
  - **Role run:** the role measured the offset, restarted ntpd and waited for a selected peer. It passed in 468 s.
  - **Result:** the measured offset afterwards was -0.0005 s.

## Root cause

1. **Why was the domain wrong?** The PDC syncs from hq-fw01, and every member follows the PDC.
   That chain is correct. Its source was wrong.
2. **Why was hq-fw01 wrong?** **The Proxmox host, a laptop, suspended for 42.6 min.**
   - The VMs were frozen with it.
   - A guest keeps counting from where it stopped (kvmclock), so after the resume every VM's wall clock was 42 min 44 s behind.
3. **Why did ntpd not correct it?** There were two reasons, one per suspend:
   - **First suspend:** its upstream was public pool servers through the host's NAT and Wi-Fi. They answered once in eight polls (reach `100`). ntpd never selected a peer, fell back to **orphan mode** (`tos orphan 12`), and served its own clock at stratum 12.
   - **Second suspend:** with a working upstream (the host), ntpd kept a selected peer 61 s ahead and did not step for at least 18 min. In this state, only a restart (`-g`) made it step.
4. **Why could the host suspend at all?**
   - The host is a laptop running a desktop session, and the session's power manager can suspend it.
   - logind already ignored the lid, but other suspend requests were not blocked: idle, the menu, or the power key.
   - This job's journal does not record which request caused the suspend. A hypervisor must never suspend, so all sleep targets are now masked.
5. **Why was it not noticed?** Every check compared clocks inside the lab, and none compared them with the outside world:
   - `ad_ds` verify checks that the PDC's source is the firewall;
   - the firewall role checked the configuration, not synchronisation;
   - the companion repo's node guardrail checks the offset to the PDC.

   An orphaned ntpd answers with stratum 12. ntpq's own offset column is not a measurement either: on br-fw01 it showed -0.675 ms while the clock was 61 s off. It shows the lowest-delay sample, and that sample predated the jump.

## Corrective and preventive actions

- [x] **The host cannot sleep (root cause).**
  - `systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target`.
  - The desktop's presentation mode is on, and light-locker no longer locks on suspend.
- [x] **Upstream on the WAN segment:** `opnsense_timeservers: [10.10.10.1, 0.opnsense.pool.ntp.org]`.
  - The host's chrony serves `10.10.10.0/24` (`/etc/chrony/conf.d/lab-ntp-server.conf`: `allow 10.10.10.0/24`). That is one hop, with no NAT and no uplink dependency.
  - The pool is only a fallback.
- [x] **Detect it, and heal it.** The `opnsense` role:
  - requires a selected upstream peer;
  - **measures** the offset with its own query (`ntpdate -q -u 10.10.10.1`);
  - restarts ntpd when the offset is 1 s or more;
  - fails unless the clock ends within 1 s with a selected peer.
- [x] **Companion repo:**
  - the hardened repository syncs from the firewall, not from AD, and steps at once when its SNTP-measured offset is 1 s or more;
  - `lab-profile.sh` starts VMs only when the host's clock is NTP-synchronised.
