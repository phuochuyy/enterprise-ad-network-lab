# SOP: onboarding a new employee (joiner)

| | |
| --- | --- |
| Owner | IT (account and equipment), HR (request and start date), the hiring manager (role and approval) |
| Trigger | An HR ticket `HR-<n>` at least **3 working days** before the start date |
| Script | `scripts/identity/Onboard-User.ps1` (dry run with `-WhatIf`) |
| Proof | `scripts/joiner-leaver-test.sh` → [joiner-leaver-test-report.md](joiner-leaver-test-report.md) |

The account gets **groups, nothing else**. Shares, drive letters and the printer near the
person follow from the groups (AGDLP, [print design](../print/README.md)), so nobody maps a drive
or adds a printer by hand, and two people in the same role always get the same access.

## 1. HR: the request (ticket)

| Field | Example | Why |
| --- | --- | --- |
| Full name, as on the ID card | Trần Thị Bình | Display name. The logon name is built from it (`binh.tran`) |
| Site | Branch | Their OU, their site group, their default printer |
| Job role | Sales | Their groups ([job-roles.json](../../scripts/identity/job-roles.json)) |
| Start date, manager, employee ID | 2026-12-08, `u.manager01`, E-0412 | Account attributes. The employee ID stops a duplicate account for a returning employee |
| For a privileged role (IT): approver | the IT manager, named in the ticket | The script refuses a privileged role without `-ApprovedBy` |

A job role that is not in `job-roles.json` is not improvised: IT adds it to the catalog first, in a
reviewed change. CI checks that its groups exist.

## 2. IT: create the account

On the admin workstation, in PowerShell with RSAT:

```powershell
cd <repo>\scripts\identity
.\Onboard-User.ps1 -GivenName 'Thị Bình' -Surname 'Trần' -Site Branch -JobRole Sales -Ticket HR-1042 `
    -Manager u.manager01 -EmployeeId E-0412 -WhatIf      # read every "What if" line
$r = .\Onboard-User.ps1 -GivenName 'Thị Bình' -Surname 'Trần' -Site Branch -JobRole Sales -Ticket HR-1042 `
    -Manager u.manager01 -EmployeeId E-0412
$r | Select-Object SamAccountName, UserPrincipalName, Groups
```

- The logon name has no marks (`binh.tran`). The display name keeps them. A second Bình Trần gets
  `binh.tran2`.
- The account is enabled with a one-time password that **must be changed at the first logon**.
  `$r.InitialPassword` is a SecureString. Show it once, to hand over in person or in a sealed
  envelope (`[Net.NetworkCredential]::new('', $r.InitialPassword).Password`), never by email or
  chat. Close the window afterwards.
- The ticket number is in the account's description. The account's notes say who approved a
  privileged role.

## 3. IT: equipment (hardware handover)

| | Done |
| --- | --- |
| PC or laptop from stock, asset tag recorded on the ticket (asset register: repo 3, GLPI) | ☐ |
| Domain-joined, in the site's Workstations OU (`playbooks/clients.yml`), patched (pilot ring rules, `docs/patching/`) | ☐ |
| Peripherals: monitor, keyboard, headset; badge from HR | ☐ |
| Handover form signed by the employee: asset tags, condition, acceptable-use policy | ☐ |

## 4. First day, with the employee

1. Sign in at their PC with the one-time password. Windows asks for a new one: at least 14
   characters, complex (domain policy).
2. Check together: **File Explorer** shows `P:` (Public) and the department drive; **Settings →
   Printers** shows the site's printer as the default. If either is missing, see the
   [printing runbook](../runbooks/printing.md), step D. Group changes apply at the next sign-in,
   and the PC needs *Always wait for the network* (`CORP-C-WorkstationBaseline`), or the
   first sign-in uses old cached groups.
3. Print one page. It must come out at their site's printer.
4. Close the ticket with the logon name, the asset tags and the time of the first sign-in.

## Never

- Copy another user's groups ("make her like Lan"): that copies Lan's exceptions too. The role
  catalog is the source.
- Create the account in `CN=Users` or put people in groups by hand to "fix" access: change the role
  in the catalog, or open a request for the resource's DL group.
- Reuse a leaver's account for a newcomer: accounts are personal (audit trail, event 307 names
  people).
