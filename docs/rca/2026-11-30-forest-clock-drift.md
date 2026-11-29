# RCA: the forest clock ran 42 minutes behind real time

| | |
| --- | --- |
| Date | 2026-11-30 |
| Severity | High: silent. Kerberos, replication and DHCP kept working, because every member followed the same wrong clock |
| Impact | hq-fw01, and through it hq-dc01 (PDC emulator) and every domain member, ran 42 min 44 s behind UTC. Log timestamps across the lab could not be compared with the host. In the companion repo (hyperv-ha-dr-lab), a hardened backup repository that follows this clock would expire its immutable restore points 42 min late, and the RPO of a restore drill would be measured against the wrong time |
| Status | Resolved. Both firewalls take time from the Proxmox host's chrony, the role fails when ntpd has no upstream, and the domain stepped to the right time on its own |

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
- **00:46.**
  - The fix is applied to both firewalls (`playbooks/firewalls.yml`).
  - Both selected `10.10.10.1` (`*`) within about 3 min and stepped.
  - hq-dc01 stepped on its next poll.
  - The Hyper-V nodes followed (`w32tm /resync`).
- **Afterwards:**
  - the pool servers answered hq-fw01 again;
  - br-fw01 also reached `162.159.200.1` through the host's NAT.

## Root cause

1. **Why was the domain wrong?** The PDC syncs from hq-fw01, and every member follows the PDC.
   That chain is correct. Its source was wrong.
2. **Why was hq-fw01 wrong?**
   - Its clock was already about 42 min behind when the VM booted, and ntpd never corrected it.
   - It got no usable reply from an upstream, so it fell back to orphan mode and kept serving its own clock.
3. **Why was the VM's clock wrong at boot?** A VM takes its wall clock from the emulated RTC, which is the host's clock at the moment QEMU starts. It then counts forward on its own (kvmclock).
   - **Probable:** the VMs started before the host's chrony had stepped the laptop's hardware clock, while the host was still on its own clock.
   - **Not proven:** the host journal is not readable by the lab user, and the hardware clock is correct now (chrony `rtcsync` writes it back).
4. **Why did ntpd not step?**
   - ntpd steps only from a selected peer.
   - Its upstream was public pool servers through the host's NAT and a laptop Wi-Fi uplink. During this period they answered once in eight polls.
   - One answer is not enough to select a peer.
5. **Why was it not noticed?** Every check compared clocks inside the lab, and none compared them with the outside world:
   - `ad_ds` verify checks that the PDC's source is the firewall;
   - the firewall role checked the configuration, not synchronisation;
   - the companion repo's node guardrail checks the offset to the PDC.

   An orphaned ntpd answers with stratum 12, so its clients are satisfied.

## Corrective and preventive actions

- [x] **Upstream on the WAN segment:** `opnsense_timeservers: [10.10.10.1, 0.opnsense.pool.ntp.org]`.
  - The host's chrony serves `10.10.10.0/24` (`/etc/chrony/conf.d/lab-ntp-server.conf`: `allow 10.10.10.0/24`). That is one hop, with no NAT and no uplink dependency.
  - The pool is only a fallback.
- [x] **Detect it:** the `opnsense` role fails unless ntpd has a selected upstream peer (`*` in `ntpq -pn`), retrying for up to 5 min after a restart.
- [x] **Companion repo:**
  - the hardened repository syncs from the firewall, not from AD, and asserts its offset with an SNTP query;
  - `lab-profile.sh` starts VMs only when the host's clock is NTP-synchronised.
- [ ] **Confirm the boot-order hypothesis** from the host journal at the next cold boot:

  ```sh
  journalctl -b -u chrony
  ```

  Look for a "System clock wrong by" line after VMs have started.
