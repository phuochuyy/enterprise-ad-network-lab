# Dual WAN at HQ (issue #42)

A factory cannot stop when its Internet line drops. HQ has a second line (ISP B, the backup). The
firewall moves users, servers and the site-to-site tunnel onto it when the main line fails, and
moves them back when the main line returns.

| | |
| --- | --- |
| Lines | ISP A (main): WAN1 `vtnet1`, 10.10.10.11 on `vmbr1`. ISP B (backup): WAN2 `vtnet2`, 10.10.20.11 on the SDN vnet `ispb` |
| Config | `opnsense_wan2`, `opnsense_gateway_group`, `opnsense_wan_far_gateway` in [host_vars/hq-fw01.yml](../../ansible/inventory/host_vars/hq-fw01.yml); `opnsense_gw_monitoring` in group_vars/firewalls.yml; [terraform/envs/lab/isp-b.tf](../../terraform/envs/lab/isp-b.tf) |
| Runbook | [ISP outage](../runbooks/isp-outage.md) |
| Proof | `scripts/drill.sh wan-failover` → [drills/wan-failover.md](../runbooks/drills/wan-failover.md) |
| Walkthrough | [docs/demo/dual-wan.md](../demo/dual-wan.md) |

## How it works

```mermaid
flowchart LR
  usr["Users, servers, guests"] --> fw["hq-fw01"]
  fw -->|"tier 1: WAN_GW 10.10.10.1<br/>monitor 8.8.8.8"| a["ISP A (vmbr1)"]
  fw -.->|"tier 2: WAN2_GW 10.10.20.1<br/>monitor 8.8.4.4"| b["ISP B (SDN ispb)"]
  a --> inet((Internet))
  b --> inet
  a --- br["br-fw01 10.10.10.12"]
  b -. "routed by the host, not NATed" .- br
```

1. **Monitoring.** dpinger probes each line through that line only: 8.8.8.8 via ISP A, 8.8.4.4
   via ISP B. Each monitor has a host route, and 1.1.1.1 and 9.9.9.9 stay free for DNS and tests.
   A line is **down** when, over a 60 s window, its loss passes 20 % or its latency passes 500 ms
   (`opnsense_gw_monitoring`; the warning levels are 10 % and 200 ms).
2. **Users' traffic.** The Internet rules (Servers, Users, Printers, DMZ, Guest: "destination not
   RFC1918") use the gateway group **WAN_FAILOVER**: tier 1 ISP A, tier 2 ISP B, trigger
   *member down*. pf routes their traffic to the active tier, and NAT uses that line's address.
3. **The firewall's own traffic** (WireGuard, DNS recursion, NTP) and rules without a gateway
   follow the default route. *Default gateway switching* moves it to the next line that is up.
4. **The tunnel.** When the default route moves, the monitor hook `50-wireguard-rebind`
   re-creates WireGuard. Its next handshake leaves from the active line, and br-fw01 follows it (WireGuard
   roaming). br-fw01 accepts the tunnel from both HQ addresses (alias `HQ_FW_WAN`).
5. **Failback** is automatic: when the main line is up for the monitoring window, traffic and the
   tunnel return to it.

## Decisions

| Decision | Why |
| --- | --- |
| **Failover, not load balancing** | The backup is a cheaper line (ADSL/4G, [contract](../operations/contracts.yml)), often metered. Sessions stay on one public address, so banking sites and VPNs do not break |
| **Monitor a public address, not the gateway** | An ISP outage usually leaves the modem up. Probing 8.8.8.8 through the line tests the line, not just the cable |
| **60 s window (OPNsense's default), down at 20 % loss or 500 ms** | A dead line is down after about 12 s of loss. Short bursts of loss do not move everyone: the first 20 s window (7 s detection in the drill) took only 4 lost probes, see *Bursts of loss* below |
| **Trigger "member down", not "packet loss"** | See *OPNsense 26.7 gateway watcher* below |
| **WAN1 as a /32 with a far gateway** | In the lab, br-fw01 is on ISP A's segment. With a /24, hq-fw01 would reach it directly over that segment. At *no carrier* FreeBSD keeps the connected route, so the tunnel could never leave the dead line. As a /32, hq-fw01 reaches the Branch through its gateway, as a real site does. ISPs often deliver a /32 anyway |
| **ISP B in Terraform (SDN), NAT by a host hook** | The bridge and its gateway address are code, not a hand-edited host file. NAT is a MASQUERADE hook ([lab-isp-b-nat](../../scripts/host/lab-isp-b-nat)), because SDN's own SNAT fixes the uplink address at apply time |

## Found while building it (measured)

- **OPNsense 26.7 gateway watcher.** In `/usr/local/opnsense/scripts/routes/gateway_watcher.php`,
  the alarm from *default gateway switching* (a transition to or from `down`) is assigned and then
  overwritten by the gateway group's own decision (`$ralarm = $gwgroups->gatewayStateChange(...)`).
  With the group's trigger on *packet loss*, a dying line goes `none → loss → down`:
  - `none → loss` raised the alarm while the line was not yet `down`, so the default route stayed;
  - `loss → down` is no change for a packet-loss group, so no alarm, and the default route
    **stayed on the dead line**. The log shows `MONITOR: WAN_GW ... loss -> down` and no routing
    run.

  With the trigger on *member down*, both decisions change on the same transition. This is worth
  reporting upstream.
- **WireGuard keeps its source address.** FreeBSD's `if_wg` remembers the address a peer was last
  reached from. After the switch, its packets still left with 10.10.10.11. OPNsense's automatic
  rule `pass out route-to (vtnet1 10.10.10.1) from (vtnet1)` then sent them to the dead line.
  Re-configuring the instance or setting the endpoint again did not help; only a new `wg`
  interface did. Hence the hook, which runs after OPNsense has reconfigured routing for the alarm.
- **br-fw01 trusted one HQ address.** Once the source was right, br-fw01 dropped the handshakes
  from 10.10.20.11 (`filterlog ... block,in ... 10.10.20.11`). The alias now holds both lines.
- **Guest Wi-Fi lost DHCP after the outage.** The first full policy test after the drill failed
  13 guest cases ("Network is unreachable": no lease). On each WAN link event OPNsense restarts
  dnsmasq, and dnsmasq binds DHCP to `*:67`. That fails while the relay for the Users VLAN holds
  `172.16.30.1:67` (`failed to bind DHCP server socket: Address already in use`), so after the
  link came back, guests had no DHCP server at all. Only the boot order (dnsmasq first) had hidden
  it. Guest DHCP now runs on Kea, which binds the guest address only. The drill checks it after
  failback.
- **SDN SNAT and DHCP Wi-Fi.** The host's Wi-Fi address changed between two applies. The SDN
  rule `SNAT --to-source <old address>` stayed first in the chain, and ISP B lost the Internet.
  Its dpinger kept probing through the stale NAT entry (a constant ICMP id refreshes conntrack),
  until dpinger was restarted. MASQUERADE avoids both problems.
- **The SDN applier** applies only when it is created. A `snat` change stayed pending until the
  applier was made to follow the zone, vnet and subnet (`replace_triggered_by`).
- **Hot-plugging WAN2** failed while the SDN bridge did not exist yet (`pve-bridge-hotplug`). The
  firewalls now depend on the applier. A pending NIC needs a stop and start of the VM from
  Proxmox, because a reboot inside the guest does not attach it.
- **State killing cut the lab's admin sessions.** Each gateway has *kill states* on, so a line
  that goes down drops its connections at once and new ones take the backup line. A rule on WAN
  gets `reply-to` its gateway, and in this lab that gateway (10.10.10.1) is also the admin host.
  During the v1.1.0 release check, the host's Wi-Fi lost 22 % of the probes for a few seconds, and
  `20-recover` logged `killing states for unreachable gateway WAN_GW`. The admin host's WinRM
  sessions to hq-dc01 were among them: the next packet found no state and was dropped, and the
  command hung until its 150 s timeout. The admin host's rules now have no `reply-to` (`reply_to:
  false`): replies follow the host route to 10.10.10.1, and their states carry no gateway. The
  drill keeps an SSH session open across the cut and checks it still answers after failback.
- **Bursts of loss.** With a 20 s window, 4 lost probes made a line *down*. During the v1.1.0
  release check, the host's uplink lost about 8 % of its packets in bursts of a few seconds
  (measured from the host itself). Both lines share that uplink, so both went down together about
  once a minute. Each time OPNsense killed their states, the Internet rules had no gateway left,
  and the hook restarted every WireGuard tunnel: the policy test's VPN path and the guest test's
  Internet cases failed. The window is now 60 s, and the hook restarts WireGuard only when the
  default route really moved (an alarm on the backup line alone no longer does).
- Each SDN apply re-runs vmbr1's `post-up` lines, so the host's MASQUERADE rule for 10.10.10.0/24
  appears several times. That is harmless, and the duplicates disappear at reboot.

## What the lab cannot show

- **Physically separate lines.** Both "ISPs" leave through the host's one Wi-Fi uplink, so the
  drill cuts the line at hq-fw01's port (link down). A real outage often keeps the link up and
  stops further upstream. The public monitor addresses detect that case too, through loss.
  The shared uplink also means a burst of Wi-Fi loss marks both lines down together for a few
  seconds (seen in the release check). A real site's two providers fail independently.
- **Inbound services on the backup line.** Nothing is published in the lab (DMZ only). With a
  published service, DNS for it would need a short TTL or a failover DNS provider.
- **Remote-access VPN (`wg1`) on the backup line.** Road-warrior clients have hq-fw01's ISP A
  address. On the backup line they would need a second endpoint (a DNS name updated on
  failover, or a second profile).
- **Branch** has one line. The same pattern applies to br-fw01 when it gets a second line.
