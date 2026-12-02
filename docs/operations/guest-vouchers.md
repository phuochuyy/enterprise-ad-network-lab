# SOP: guest Wi-Fi vouchers (reception and IT)

| | |
| --- | --- |
| Owner | IT technician (batches, the firewall), reception (handing out, the log) |
| Design | [Guest Wi-Fi](../network/guest-wifi.md) |
| Rule | One voucher per visitor (one device). Never write a voucher on a whiteboard or share it in a chat group |

Reception never logs in to the firewall: IT prints vouchers in batches, and reception hands them
out and keeps the log. A voucher's clock starts at its **first login**.

## IT: a new batch (monthly, or when fewer than 10 are left)

1. Firewall GUI (from the Mgmt VLAN or the admin VPN): **Services → Captive Portal → Vouchers**,
   database **Guest vouchers**, **Create vouchers**:

   | Field | Day visitors | Contractors (a week) |
   | --- | --- | --- |
   | Validity | 10 hours | 5 days |
   | Expires in (unused) | 30 days | 30 days |
   | Number of vouchers | 50 | 10 |
   | Groupname | `day-2026-12` | `contractor-2026-12` |

2. The GUI downloads a CSV with the names and passwords. Print it as cards (name, password, "valid
   10 h from first use", the SSID), cut them, and **delete the CSV**. The firewall keeps only the
   password hashes.
3. Hand the cards to reception in a sealed envelope, signed for. Note the group in the ticket.
4. At the end of the month, **Drop expired vouchers** for last month's groups.

## Reception: a visitor asks for Wi-Fi

1. Take the next card from the envelope (kept locked in the drawer).
2. Write in the **guest Wi-Fi log**: date and time, visitor's name and company, the employee they
   visit, the voucher name (not the password).
3. Give the card: "Connect to *Guest*, open any web page, the login page appears, enter the two
   codes".
4. Problems: *no login page* → open `http://neverssl.com` (an HTTPS page cannot be redirected).
   *Wrong code* → check 0/O and 1/l: the cards use neither, so the visitor misread a different
   character. *Worked yesterday, not today* → the voucher expired: give a new card and log it.

## When something goes wrong

| Situation | Action | Who |
| --- | --- | --- |
| A visitor misuses the connection | Find the session (Services → Captive Portal → Sessions: voucher, IP, MAC) and **Disconnect** it. Then expire the voucher (Vouchers → the group → the voucher → Expire). The log names the visitor | IT |
| Envelope lost | Drop the whole group, print a new batch | IT |
| "The Wi-Fi is slow" | 10 Mbit/s per guest is by design. If the whole guest network is slow, check the WAN (weekly health check W7) | IT |
| An employee wants a voucher for a company laptop | Refuse: company devices belong on the company network ([onboarding](../identity/onboarding.md)) | Reception → IT |

## Evidence

- The guest Wi-Fi log (paper or a shared sheet), kept for a year.
- The portal's own log on the firewall (System → Log Files → Captive Portal): `AUTH <voucher>
  (<IP>) zone 0`, `LOGOUT ...`.
