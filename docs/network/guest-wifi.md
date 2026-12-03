# Guest Wi-Fi (issue #41)

Visitors, drivers and personal phones get **the Internet and nothing else**. Access needs a
voucher from reception, each guest gets a bandwidth share, and a voucher stops working on its own.

| | |
| --- | --- |
| Network | VLAN 70 `GUEST`, 172.16.70.0/24 on hq-fw01 (the SSID of the access points maps to it) |
| Config | `opnsense_guest`, the GUEST rules and the shaper pipes in [host_vars/hq-fw01.yml](../../ansible/inventory/host_vars/hq-fw01.yml) |
| SOP | [Guest vouchers: reception and IT](../operations/guest-vouchers.md) |
| Proof | `scripts/guest-wifi-test.sh` → [guest-wifi-test-report.md](guest-wifi-test-report.md); the pre-login cases in `scripts/fw-policy-test.sh` |
| Walkthrough | [docs/demo/guest-wifi.md](../demo/guest-wifi.md) |

## How a guest gets on

```mermaid
sequenceDiagram
    participant P as Visitor's phone
    participant F as hq-fw01 (GUEST, 172.16.70.1)
    participant I as Internet
    P->>F: DHCP
    F-->>P: 172.16.70.100-199, gateway and DNS = 172.16.70.1, 4 h lease
    P->>F: http://any-site/
    F-->>P: 302 to the portal http://172.16.70.1:8000
    P->>F: voucher name + password (from reception)
    F-->>P: AUTHORIZED (session: voucher, IP, MAC)
    P->>I: anything public, 10 Mbit/s down / 5 up
    Note over F: logout, 30 min idle, 10 h, or the voucher's validity ends: the session is cut
```

## Design

| Decision | Why |
| --- | --- |
| **Own VLAN, firewall as its only gateway** | The company VLANs stay one firewall hop away, and that hop allows nothing towards them |
| **Allowed: any public destination; denied: every RFC1918 address** | Phones need more than web ports (mail, push, VPNs, QUIC). Private addresses cover the company VLANs, the Branch through the tunnel, the WAN segment and the firewall's own GUI and SSH. Pre-login and post-login denials are both tested |
| **DHCP and DNS from the firewall** | The company DHCP runs on the DCs (relayed), and guests must not talk to the DCs. Kea serves only `GUEST`, bound to the guest address, and Unbound on the firewall resolves for guests. Kea and not dnsmasq: dnsmasq binds DHCP to every address, so it could not restart while the relay for the Users VLAN held port 67, and every WAN link event left guests without DHCP (found by the dual WAN drill, #42). No outside DNS before login, so a resolver cannot be used to tunnel around the portal |
| **Captive portal with vouchers** | No shared Wi-Fi password that spreads and never changes. A voucher is personal, starts on first use, and expires. The portal's log ties a session to a voucher and a MAC address, and the reception log ties the voucher to a visitor |
| **Readable vouchers (6 + 8 characters, no 0/O, 1/l/I or punctuation)** | They are read aloud and typed on phones. The default alphabet produced names like `dI\Mijof` (measured). Eight characters of the readable alphabet are about 46 bits: far beyond guessing through the portal while a voucher lives |
| **One device per voucher, 30 min idle, 10 h hard limit** | A voucher handed on is a voucher shared. A phone that left the building frees its session. Nothing runs overnight on a day voucher |
| **10 Mbit/s down, 5 up, per guest** | Dummynet pipes with a per-address mask: each guest gets its own share, so one download cannot starve the others or the factory's line |
| **The portal adds its own rules** (`disableRules=0`) | Before login only DNS and the login page answer. The interface rules apply after it |

The guest network sits inside HQ's supernet (172.16.0.0/16), which br-fw01 trusts for AD traffic
through the tunnel. That is safe because a guest packet to any private address is dropped at
hq-fw01 before it can enter the tunnel. The test checks the Branch DC explicitly.

## What the lab cannot show, and production needs

- **Access points**: the SSID mapped to VLAN 70, with **client isolation** on, so guests cannot
  reach each other's phones. Client isolation is an AP setting, and the lab has no AP.
- **HTTPS on the portal**: the login page is served over HTTP on port 8000, so a voucher crosses
  an open guest Wi-Fi in clear. Production gives the zone a certificate and a server name (the
  issuing CA of #35 can sign it), or uses WPA2/3 with a password printed on the voucher card.
- **Branch**: the same pattern on br-fw01 (VLAN 170, 172.17.70.0/24) when the Branch gets guests.
- **Retention of the portal log**: who was online when, kept as long as local law requires.

## Measured while building it

- The first version put the guests on **VLAN 50, 172.16.50.0/24**: the iSCSI-A fabric of the
  companion repo `hyperv-ha-dr-lab`, on the same HQ trunk (`vmbr10`), and listed as reserved in
  the architecture table. With that repo's VMs running, hq-fw01 would have joined an unrouted
  storage network and served DHCP and the portal on it. The Hyper-V VMs were off, so nothing
  collided. Guests moved to VLAN 70, and the plan is now checked: `opnsense_reserved_vlans`
  (group_vars/firewalls.yml) is refused by the role before every render, and
  `tests/firewall/test_vlan_plan.py` (CI) checks overlaps, the architecture table and the probes.

- The portal answers a bare `POST` to `.../access/logoff/0/` with its HTML page. A form `POST`
  (what the portal page sends) logs the session out.
- Before login, port 443 **of the firewall** answers: the portal adds `rdr ... to (self) port https ->
  127.0.0.1 port 8000`, so a phone that typed the firewall's address lands on the login page. The
  first policy run expected a timeout there and failed (91/92). The test now proves that what
  answers is the portal page (plain HTTP, no TLS) and not the GUI, and that 443 is closed after
  login.
- Company clients resolve names through the DCs only, so the bandwidth reference (the users'
  probe) gets the download server's address from the guest probe (`curl --resolve`).
