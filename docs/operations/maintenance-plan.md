# Preventive maintenance plan

The calendar a two-person IT team at a small factory (HQ and a branch) follows to find problems
before users do. Every item has an owner, a checklist and the **evidence** that it was done. Most
weekly evidence is collected by one read-only script, so the team's time goes to the findings,
not to clicking through consoles.

| | |
| --- | --- |
| Weekly evidence | `scripts/weekly-health-check.sh` → [weekly-health-report.md](weekly-health-report.md), one row per run in [health-history.md](health-history.md) |
| What "healthy" means | [health-baseline.yml](health-baseline.yml): thresholds, required services, the exact members of the admin groups, accepted exceptions with reasons |
| Contracts and vendors | [contracts.yml](contracts.yml) and [vendor-register.md](vendor-register.md) |
| Walkthrough | [docs/demo/maintenance.md](../demo/maintenance.md) |

## Roles and RACI

| Role | Who |
| --- | --- |
| **IT lead** (ITL) | Owns the plan, decides on findings, signs off the monthly review |
| **IT technician** (ITT) | Runs the checks, fixes, keeps the evidence |
| **Managers** (MGR) | Confirm who in their department needs which access |
| **HR** | Joiners and leavers ([SOPs](../identity/onboarding.md)), the source of truth for who works here |
| **Finance / purchasing** (FIN) | Pays and signs contracts and renewals |
| **Vendors** (VEN) | ISPs, printer service, UPS service, licensing partner: [vendor-register.md](vendor-register.md) |

R = does it, A = answers for it (one per row), C = consulted, I = informed.

| Activity | ITL | ITT | MGR | HR | FIN | VEN |
| --- | --- | --- | --- | --- | --- | --- |
| Daily and weekly checks (D, W) | A | R | | | | |
| Patch window (M1) | A | R | I | | | |
| Account and access review (M2, Q3) | A | R | C | C | | |
| Compliance scan and software review (M3, M4) | A | R | I | | | |
| Restore test, DR drill (M5, Q1) | A | R | I | | | |
| Printer and UPS service (M7, Q2) | I | A | | | | R |
| Contract renewals (W10, Y1) | A | R | | | C | C |
| Plan and runbook review (Q4) | A | R | C | | | |

## Daily (start of the working day, 10 minutes)

| ID | Check | How | Evidence | Owner |
| --- | --- | --- | --- | --- |
| D1 | Last night's backups succeeded | Veeam console: Home → Last 24 hours, or the job e-mail ([hyperv-ha-dr-lab](https://github.com/phuochuyy/hyperv-ha-dr-lab)) | A failed job has a ticket the same morning | ITT |
| D2 | Alerts and the helpdesk queue | Monitoring dashboard and GLPI (repo 3, planned); until then the weekly script | Tickets updated | ITT |
| D3 | Walk-around: server room temperature, UPS display (on mains, no alarm), rack lights, printers (paper, toner, error lights) | Eyes | A note in the ticket for anything abnormal | ITT |

## Weekly (Monday morning, 30 minutes)

Run `scripts/weekly-health-check.sh`. Every row of the report carries one of these IDs. A row that
is **WARN** or **FAIL** becomes a ticket, and the action goes in [health-history.md](health-history.md).

| ID | Check | Evidence in the report | If not OK |
| --- | --- | --- | --- |
| W1 | Backups restore: the automated restore verification passed in the last 7 days | Newest row of `verify-history.md` (repo 2) | Repo 2 runbooks; run `restore-verify.sh` |
| W2 | Capacity: every volume ≥ 20% free, Proxmox storages, printer containers, DHCP scopes < 80% in use | `volume ... free`, `DHCP scope ...` rows | Clean up or extend; [dhcp-exhaustion.md](../runbooks/dhcp-exhaustion.md) |
| W3 | Active Directory: dcdiag tests and inbound replication on each DC | `dcdiag ...`, `inbound replication` rows | [dc-failure.md](../runbooks/dc-failure.md) |
| W4 | Patching: newest update ≤ 35 days old, no reboot pending | `days since the newest update` rows | M1 window; [docs/patching](../patching/README.md) |
| W5 | Required services running; no unexpected shutdown or disk error in 7 days | `required services`, `unexpected shutdown` rows | Event Viewer on the host; a disk error means a hardware ticket |
| W6 | Printing: no job stuck > 60 min, the print server reaches every printer | `queue ...`, `reaches ... on 9100` rows | [printing.md](../runbooks/printing.md) |
| W7 | Firewalls: gateways up, configuration history kept | `gateways up`, `configuration history` rows | [vpn-down.md](../runbooks/vpn-down.md); the ISP (vendor register) |
| W8 | Time: every host within 1 s of the PDC, the PDC synchronized from NTP in the last 24 h | `clock offset`, `PDC synchronizes` rows | `w32tm /resync`; Kerberos fails at 5 min |
| W9 | Certificates: none expires within 30 days | `computer certificates valid` rows | Renew before the date |
| W10 | Contracts: no renewal decision due within 60 days without an owner acting on it | `W10` rows | [vendor-register.md](vendor-register.md) |
| W11 | Privileged access: Domain/Enterprise/Schema Admins, Tier 0 and the DCs' Administrators are exactly as in the baseline | `members of ...` rows | **FAIL = security incident** until explained: who added whom, when (event 4728/4732 on the DCs) |

## Monthly

| ID | When | Task | Evidence |
| --- | --- | --- | --- |
| M1 | Week after the 2nd Tuesday | Patch window by rings: pilot (br-cl01, hq-lnx01) → Branch DC → HQ (`scripts/patch.sh`) | [patch-gate report](../patching/README.md); W4 green next Monday |
| M2 | First Monday | Account review: leavers past 90 days deleted (offboarding SOP), unused accounts asked about, the never-expires list unchanged | M2 rows of the weekly report; the deletions in the ticket |
| M3 | First week | CIS compliance scan (`scripts/ansible.sh playbooks/compliance.yml`): no open finding | [compliance-report.md](../hardening/compliance-report.md) not older than 31 days |
| M4 | First week | Software: `playbooks/software.yml`, then a decision on every ⚠️ unapproved program | [software-inventory.md](../clients/software-inventory.md) |
| M5 | Mid-month | Restore test of one server and one file share (repo 2 `backup-restore-test.sh`) | Restore report in repo 2 |
| M6 | Mid-month | Firewalls: OPNsense firmware check (System → Firmware), then the config exported to git (`playbooks/firewalls-export.yml`) and the policy test (`scripts/fw-policy-test.sh`) | Commit of the export; policy test report |
| M7 | Per contract (6-monthly) | Printer service visit: counters, parts, cleaning | Vendor's service sheet attached to the ticket |

## Quarterly

| ID | Task | Evidence |
| --- | --- | --- |
| Q1 | DR drill: a DC lost, the HQ backup repository lost (repo 2 `dr-drill.sh`), with the RTO measured | Drill report in repo 2 |
| Q2 | UPS: battery self-test and a runtime test with the vendor (does it last until the servers shut down?) | Vendor report; the measured runtime |
| Q3 | Access review: each manager confirms the members of their department's groups and share access | Signed list per department in the ticket |
| Q4 | Review this plan, the runbooks, the baseline and the vendor register: what was missed this quarter? | A pull request with the changes |
| Q5 | Capacity trend: host memory and storage growth (repo 2 `capacity-run.sh`, Proxmox graphs) | Capacity report; purchase request if needed |

## Yearly

| ID | Task |
| --- | --- |
| Y1 | Licences and contracts: true-up, renewals, compare offers before the notice deadlines (W10 warns 60 days ahead) |
| Y2 | Rotate the `krbtgt` password twice, at least 10 hours apart (the TGT lifetime), with Microsoft's reset script, after a replication check |
| Y3 | Hardware lifecycle: warranty end dates, PCs older than 5 years, UPS batteries older than 3 years |
| Y4 | Business continuity table-top: the factory without Internet, without the server room, without IT staff for a week |

## Why it is built this way

- **Evidence, not ticks.** A ticked box says someone meant to look. A report generated from the
  machines says what was there, and the history shows it was done every week.
- **The baseline is code.** Accepting an admin, a never-expiring password or a looser threshold is a
  pull request with a reason. The next run then holds everyone to it.
- **SKIP is not OK.** The lab runs in profiles, so a stopped host is reported as SKIP. In production
  every host is always on, and a SKIP would be a finding.
- **The script only reads.** It is safe to run any time, by anyone on the team, and it never
  becomes the change that broke something.
