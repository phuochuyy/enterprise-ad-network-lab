# Walkthrough: dual WAN with automatic failover (issue #42)

About 5 minutes, one window at a time. It shows [the design](../network/dual-wan.md) and
[the runbook](../runbooks/isp-outage.md) in the tools an admin uses: the OPNsense GUI of hq-fw01,
the Proxmox UI, and a user's machine.

Before you record:

- Run the `ad-lab` profile. Keep a users' probe: `KEEP=1 scripts/drill.sh wan-failover` leaves
  `hq-prb03` (VM 953, VLAN 30). Destroy it afterwards with
  `TF_ENV=fw-test scripts/tf.sh destroy -target='module.probe["hq-usr"]'`.
- Open the OPNsense GUI of hq-fw01 from the admin host (`https://10.10.10.11`), the Proxmox UI,
  and the probe's console. On the probe, start a loop:
  `while :; do date +%T; curl -s -o /dev/null -m 2 -w '%{http_code}\n' https://1.1.1.1; sleep 1; done`.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. Two lines | OPNsense: **Interfaces → Overview** | WAN 10.10.10.11/32 (ISP A) and WAN2 10.10.20.11/24 (ISP B), both up |
| 2. Monitoring | **System → Gateways → Configuration** | `WAN_GW` (monitor 8.8.8.8, priority 1) and `WAN2_GW` (8.8.4.4, priority 2), both *Online* with their latency. Open one: thresholds 10/20 % loss, 200/500 ms |
| 3. The group | **System → Gateways → Group**, `WAN_FAILOVER` | Tier 1 WAN_GW, tier 2 WAN2_GW, trigger *Member down* |
| 4. The rules | **Firewall → Rules → USERS** | "Users to Internet web" has gateway `WAN_FAILOVER`; rules to internal networks have none |
| 5. Cut the line | Proxmox UI: hq-fw01 → **Hardware** → net1 → *Disconnect* | Within a few seconds, the probe's loop shows `000` for a few lines, then `301` again. Back in OPNsense, **System → Gateways**: WAN_GW *Offline*, WAN2_GW *Online* |
| 6. The evidence | **System → Log Files → Gateways**, then **General** | `ALERT: WAN_GW ... loss -> down`, `setting inet default route to 10.10.20.1`, `wireguard-rebind: gateways WAN_GW changed` |
| 7. The tunnel | br-fw01 GUI (`https://10.10.10.12`): **VPN → WireGuard → Status** | HQ's peer endpoint is now 10.10.20.11, with a recent handshake. Branch is still reachable from the probe |
| 8. Failback | Proxmox: net1 → untick *Disconnect* | WAN_GW *Online* again, the default route via 10.10.10.1, the probe's loop never shows `000` |
| 9. Proof | GitHub: `docs/runbooks/drills/wan-failover.md` | The same steps automated, with the outage measured from the users' side |

Things to say:

- *Why monitor 8.8.8.8 and not the ISP's router?* A real outage often leaves the modem up. Pinging
  a public address through the line tests what users need.
- *What broke on the first try?* Three things, all measured and fixed:
  - the default route stayed on the dead line (an OPNsense 26.7 gateway-watcher bug, avoided by
    the trigger);
  - WireGuard kept sending from the dead line's address;
  - the Branch only trusted HQ's main address.

  The design page has the details.
- *What about the admins' VPN?* It points at the main line's address. A second endpoint or a DNS
  name is the next step, and it is listed as a limit.
