# Runbook: Internet line down at HQ (ISP outage)

| | |
| --- | --- |
| Service | HQ's Internet: ISP A (main, WAN1 10.10.10.11) and ISP B (backup, WAN2 10.10.20.11) on hq-fw01, with automatic failover ([design](../network/dual-wan.md)) |
| Severity | **Medium** while the backup line carries the site: everything works, slower and possibly metered. **High** if both lines are down: no Internet, no tunnel to Branch |
| Drill | `scripts/drill.sh wan-failover` → [drills/wan-failover.md](drills/wan-failover.md) (the main line cut on the live lab) |
| Vendors | [contracts.yml](../operations/contracts.yml): *Internet - main line* (ISP A), *Internet - backup line* (ISP B). Contract numbers and SLAs are there |

## Symptoms

- On the main line going down, users see a few seconds without the Internet (about 7 s in the
  first drill, with a 20 s monitoring window; the 60 s window adds about 5 s). Then everything works again on the backup line, at its lower speed. Downloads and calls
  that were open at that moment drop and must be restarted.
- hq-fw01, **System → Gateways → Configuration**: `WAN_GW` shows *Offline* and `WAN2_GW` *Online*.
  The dashboard's Gateways widget shows the same.
- The gateway log (**System → Log Files → Gateways**) has
  `ALERT: WAN_GW (Addr: 8.8.8.8 Alarm: loss -> down ...)`. The general log has
  `ROUTING: setting inet default route to 10.10.20.1` and
  `wireguard-rebind: gateways WAN_GW changed`.
- The weekly health check, if it ran during the outage, has a FAIL on *W7 gateways up*.

## Impact (measured in the drill)

| Keeps working | Stops or degrades |
| --- | --- |
| Internet for every VLAN that has it (users, servers' updates, guests), through ISP B | Connections open at the moment of the switch: they reset and must reconnect |
| The tunnel to Branch: it follows HQ to the backup line (about 7 s), so AD, file shares and printing across sites continue | Remote-access VPN for admins (`wg1`): its clients point at ISP A's address |
| Everything inside HQ: logons, file shares, printing, DHCP (guest Wi-Fi included: checked after failback) | Bandwidth: the backup line's speed, shared by everyone (guests keep their per-guest limit) |

## Triage

1. **Is it really the line?** On hq-fw01, **Interfaces → Overview → WAN**: *no carrier* means a
   cable or modem problem on site. If the link is up, check whether the gateway (10.10.10.1) still
   answers: **Interfaces → Diagnostics → Ping**, source *WAN*. If it answers, the problem is
   upstream at the ISP.
2. **Did failover work?** **System → Gateways → Configuration** has `WAN2_GW` *Online*, and
   **System → Routes → Status** shows the default route via 10.10.20.1. On br-fw01,
   **VPN → WireGuard → Status** shows HQ's endpoint as 10.10.20.11 with a recent handshake.
3. **If the default route stayed on the dead line:** **System → Gateways → Configuration**, edit
   `WAN_GW`, tick *Mark Gateway as Down*, then apply. This forces the switch. Clear the mark after
   the incident. A trigger set back to *packet loss* causes this; see the design page.
4. **If the tunnel did not follow:** check that the hook exists on hq-fw01:
   `ls /usr/local/etc/rc.syshook.d/monitor/50-wireguard-rebind`. Restart WireGuard by hand:
   **VPN → WireGuard → General**, turn it off and on.

## What to tell users

When the main line goes down, post this in the company chat and on reception's screen, so that
nobody opens a ticket for slowness:

> The main Internet line is down; we are on the backup line. Everything works, but large
> downloads and video calls are slower. Please postpone big uploads and updates. We will tell you
> when it is fixed.

When the main line is back: "The main Internet line is back. Thank you for your patience."

## When to call the provider

| Situation | Action |
| --- | --- |
| *No carrier* on WAN1 | Check the cable and the modem on site first (power, lights). Still down after a modem restart: call ISP A |
| Link up, the gateway does not answer, or loss above 20 % | Call ISP A at once with the contract number. Ask for an incident number and an estimated time to repair. Write both in the ticket |
| Still down after the SLA's repair time | Escalate with ISP A (the SLA is in contracts.yml) and record the breach for the contract review (credit) |
| The **backup line** is down (`WAN2_GW` *Offline*) while the main line is fine | No user impact, but HQ has no protection. Call ISP B the same day |
| **Both lines down** | Severity high. Call both ISPs. Tell users and Branch (by phone). Branch keeps its own Internet and DC, see [VPN down](vpn-down.md) |

## Recovery

Failback is automatic. When ISP A is stable for the monitoring window (60 s), the default route
and the Internet rules return to it, and the tunnel follows. The drill measured no gap for users.
Check afterwards:

- **System → Gateways → Configuration**: both lines *Online*, and no *Mark Gateway as Down* left
  ticked;
- the route status shows the default route via 10.10.10.1 again;
- br-fw01 shows HQ's endpoint as 10.10.10.11 again.

Close the ticket with the ISP's incident number, the start and end times from the gateway log, and
the time on the backup line (for the monthly report and the contract review).
