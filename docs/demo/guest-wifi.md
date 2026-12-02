# Walkthrough: guest Wi-Fi with vouchers (issue #41)

About 5 minutes, one window at a time. It shows [the design](../network/guest-wifi.md) and
[the SOP](../operations/guest-vouchers.md) in the tools an admin uses: the OPNsense GUI, and a
visitor's device.

Before you record:

- Run the `ad-lab` profile, and create the guest probe and keep it: `KEEP=1 scripts/guest-wifi-test.sh`
  (destroy it afterwards with `TF_ENV=fw-test scripts/tf.sh destroy -target='module.probe["hq-gst"]' -target='module.probe["hq-usr"]'`).
- Open the OPNsense GUI of hq-fw01 from the admin host (`https://10.10.10.11`) and the guest
  probe's console in the Proxmox UI (`hq-prb09`, VM 961).

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The network | OPNsense: **Interfaces → Overview**, then **Firewall → Rules → GUEST** | VLAN 50 `GUEST` 172.16.50.1/24. Two rules: DNS to the firewall, and "any, destination **not** RFC1918". Everything else is dropped |
| 2. The portal | **Services → Captive Portal → Administration**, the zone *Guest Wi-Fi* | Interface GUEST, authenticate with *Guest vouchers*, idle 30 min, hard 600 min, no concurrent logins |
| 3. A batch | **Services → Captive Portal → Vouchers**, Create vouchers: validity 10 h, 3 vouchers, group `demo` | The CSV download: readable codes, no 0/O or 1/l. Say what reception does with them (SOP) |
| 4. The visitor | Guest probe console: `curl -sI http://example.com` | `302` to `http://172.16.50.1:8000/...`: the login page. `curl -m 5 https://1.1.1.1` fails: no Internet yet |
| 4. The visitor | `curl -X POST --data-urlencode user=<name> --data-urlencode password=<password> http://172.16.50.1:8000/api/captiveportal/access/logon/0/` (what the login page sends) | `"clientState":"AUTHORIZED"`. `curl -sI https://1.1.1.1` now answers |
| 5. Still a guest | `nc -vz -w 3 172.16.20.11 445` (the DC), `nc -vz -w 3 172.16.50.1 443` (the GUI) | Both time out: the Internet only |
| 6. The admin view | OPNsense: **Services → Captive Portal → Sessions** | The session: voucher, IP, MAC, start time. **Disconnect** it, and the probe's `curl https://1.1.1.1` fails again |
| 7. Bandwidth | **Firewall → Shaper → Pipes** | `guest-down` 10 Mbit/s with mask *destination*, `guest-up` 5 Mbit/s with mask *source*: a share per guest |
| 8. Proof | GitHub: `docs/network/guest-wifi-test-report.md` | Every step above automated, plus a voucher's expiry and the bandwidth measured against an unshaped client |

Things to say:

- *Why not a Wi-Fi password on the wall?* It spreads, never changes, and does not say who was online.
  A voucher is personal and expires.
- *Why "not RFC1918" and not "ports 80 and 443"?* Phones use many ports (mail, push, VPN, QUIC).
  What matters is that nothing private is reachable, and the test proves that.
- *What is missing in the lab?* The access point, with client isolation, and HTTPS on the portal.
  The design page says how production does it.
