# SOP: offboarding an employee (leaver)

| | |
| --- | --- |
| Owner | HR (notice, last day), IT (access and equipment), the manager (what happens to the person's work) |
| Trigger | An HR ticket `HR-<n>`. For a dismissal: **at the time of the conversation**, not at the end of the day |
| Script | `scripts/identity/Offboard-User.ps1` (dry run with `-WhatIf`) |
| Proof | `scripts/joiner-leaver-test.sh` → [joiner-leaver-test-report.md](joiner-leaver-test-report.md) |

Access goes **first**, the equipment and data follow. The account is disabled and kept, not
deleted: files stay attributable, the audit trail (event 307, file access) keeps a name, and an
error can be undone.

## 1. IT: close access (minutes)

```powershell
cd <repo>\scripts\identity
.\Offboard-User.ps1 -Identity binh.tran -Ticket HR-1077 -WhatIf   # read every "What if" line
.\Offboard-User.ps1 -Identity binh.tran -Ticket HR-1077
```

The script, in this order:

1. writes the user's groups and former OU to the account's notes (`info`): the handover list, and
   the undo;
2. **disables** the account and sets a random password nobody knows;
3. removes **every group** but Domain Users. Shares, drive maps and printers go with them;
4. moves the account to `OU=Leavers` and writes `Left <date> - <ticket>` in its description.

It refuses Tier 0 accounts (they follow the Tier 0 process: [ADR-0007](../adr/0007-tiered-admin-and-automation-identity.md)),
and an account that has already been offboarded.

What the script cannot do, and the ticket must say:

| | Done |
| --- | --- |
| The person is still signed in somewhere? A disabled account cannot sign in again, but a session that is already open lives until it signs out. Sign them out: `quser /server:<pc>`, then `logoff <id> /server:<pc>` | ☐ |
| Kerberos tickets already issued stay valid up to 10 h for services that do not re-check the account. For a dismissal, also reset the password a second time after 10 h | ☐ |
| Shared or service passwords they knew (a shared mailbox, a vendor portal, a machine's local admin): rotate them. Local admin is LAPS: `Reset-LapsPassword` on the machines they administered | ☐ |
| VPN: they are not a remote-access peer (admins only, [ADR-0005](../adr/0005-site-to-site-and-remote-access-vpn.md)). If they were, remove the peer from the firewall config | ☐ |

## 2. The manager: the person's work

- Department shares belong to the department: nothing moves. Files the person kept elsewhere
  (their desktop) are copied to the department share by IT, at the manager's request in the
  ticket, before the PC is reimaged.
- Mail and external accounts (no mail server in this lab): the manager names who receives what.
  IT records it in the ticket.

## 3. IT: equipment

| | Done |
| --- | --- |
| PC or laptop, badge and peripherals returned against the handover form (asset tags) | ☐ |
| Data the manager asked for is copied, then the PC is wiped and reimaged before reuse | ☐ |
| The asset register shows the asset back in stock (repo 3, GLPI) | ☐ |

## 4. Retention

- The disabled account stays in `OU=Leavers` for **90 days** (re-hire, audits, file ownership
  questions), then is deleted in a reviewed monthly clean-up. The AD Recycle Bin can still
  restore it for 180 days after that (#33).
- A returning employee gets their old account back. IT re-enables it and applies the role
  from the catalog. It is never created a second time: the onboarding script refuses an employee
  ID that already has an account.

## Undo (an offboarding by mistake)

The notes (`info`) hold the former groups and OU. Move the account back, re-add the groups
listed there, re-enable it, and give a new one-time password (`Set-ADAccountPassword -Reset`, then
`Set-ADUser -ChangePasswordAtLogon $true`). Record it on the ticket.
