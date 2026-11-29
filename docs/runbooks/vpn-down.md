# Runbook: site-to-site VPN down

| | |
| --- | --- |
| Service | WireGuard `wg0` between hq-fw01 and br-fw01: UDP 51820 between the WAN addresses 10.10.10.11 and 10.10.10.12, tunnel 172.31.255.1/30 to .2, PSK ([ADR-0005](../adr/0005-site-to-site-and-remote-access-vpn.md)) |
| Severity | High: the sites are split. Each site keeps running on its own DC, but Branch loses the HQ file server |
| Drill | `scripts/drill.sh vpn-down` → [drills/vpn-down.md](drills/vpn-down.md) (real outage on the live lab) |

## Symptoms

- Branch users cannot open `\\corp.huylab.internal\Shares`. The only targets are on hq-fs01
  at HQ.
- Admins cannot reach the other site's servers. Remote-access admins (`wg1` on hq-fw01) cannot
  reach Branch.
- On the DCs:
  - `repadmin /showrepl` shows the cross-site links failing with **1722** (RPC server
    unavailable) or **8524** (DSA operation unable to proceed: DNS lookup failure);
  - `Get-DhcpServerv4Failover` shows **CommunicationInterrupted**.
- On the firewalls: `wg show wg0` shows the latest handshake older than **2 min** (a live tunnel
  renews it every 2 min), or no `wg0` at all.

## Impact (measured in the drill)

| Keeps working | Stops |
| --- | --- |
| Logons, Kerberos and DNS at each site, served by that site's DC (all zones are AD-integrated on both) | Branch → HQ file shares (hq-fs01) |
| DHCP at each site: the local DC serves its share of the pool in CommunicationInterrupted, and extends leases | AD replication between the sites; changes queue until the tunnel returns |
| Internet egress at each site | Admin access across sites, and remote access to Branch |

Changes made during the outage, such as a password reset at HQ, reach the other site only after
recovery. A user locked out at one site can still log on at the other.

## Triage (10 min)

1. **Tunnel state, on both firewalls** (SSH as root with the lab key):

   ```sh
   wg show wg0                      # peer, endpoint, latest handshake, transfer
   wg show all latest-handshakes    # epoch seconds; compare with: date +%s
   ifconfig wg0                     # does the interface exist?
   ```

2. **Underlay.** Does the WAN path work? From br-fw01: `ping -c3 10.10.10.11`. If the WAN is
   down, it is a host or provider problem (the Proxmox bridge `vmbr1`), not WireGuard.
3. **Recent changes.**
   - Firewall: `/conf/config.xml` differs from the desired state (`opnsense` role).
   - Keys: `~/.config/lab/secrets.json`.

   Keys or the PSK change when a firewall is rebuilt without the secrets file.
4. **Filter log** on the firewall: is UDP 51820 from the peer's WAN blocked?

   ```sh
   grep 51820 /var/log/filter/latest.log | tail
   ```

## Recovery

1. **Restart the tunnel the way the GUI applies it**, on the side that is down (or on both):

   ```sh
   configctl wireguard configure
   ```

   > ⚠️ Do not use `configctl wireguard stop` / `start` / `restart` on their own: without `-a` or an
   > instance UUID the script only prints its usage, **and configctl still answers OK** (found in
   > the first drill run). `configure` passes `-a`. The direct form is
   > `/usr/local/opnsense/scripts/wireguard/wg-service-control.php -a restart`.

2. **If the configuration has drifted** (keys, peers, rules), converge it from code. The role
   asserts a fresh handshake at the end:

   ```sh
   scripts/ansible.sh playbooks/firewalls.yml
   ```

3. **Catch up AD replication** on each DC once the tunnel is up. Replication would also catch up
   on its own within the site link interval.

   ```powershell
   repadmin /syncall /AdeP          # on a DC's console or an RDP session
   ```

   Over WinRM (NTLM) `/syncall` fails with *Access is denied*: it binds to the DCs by their GUID
   names with a network logon that has no credentials (a double hop). Over WinRM, pull per
   partition on each DC instead:

   ```powershell
   foreach ($nc in (Get-ADRootDSE).namingContexts) { repadmin /replicate localhost <other-dc>.corp.huylab.internal $nc }
   ```

4. **DHCP** returns to Normal on its own once the partners reach each other again.

## Verification

- `wg show all latest-handshakes`: the timestamp is newer than the restart.
- From HQ, the Branch DC answers: `Test-NetConnection 172.17.20.11 -Port 389`, or from
  hq-lnx01: `timeout 5 bash -c '</dev/tcp/172.17.20.11/389'`.
- `repadmin /showrepl` on both DCs shows no failing links. `repadmin /replsummary` shows 0
  failures.
- `Get-DhcpServerv4Failover` shows Normal on both DCs.
- Run `scripts/fw-policy-test.sh` to prove the whole cross-site policy again (58 cases).
