# Walkthrough: the Monday health check (issue #43)

About 5 minutes, one window at a time. It shows the weekly routine of the
[maintenance plan](../operations/maintenance-plan.md): run one read-only check, read the findings,
act on one, and look at the evidence it left.

Before you record:

- Run the `ad-lab` profile (`hyperv-ha-dr-lab/scripts/lab-profile.sh ad-lab`).
- Have a terminal on the admin host in the repository, and br-cl01's console in the Proxmox UI,
  signed in as `CORP\Administrator`, with ADUC open.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The plan | GitHub: `docs/operations/maintenance-plan.md` | Daily, weekly, monthly, quarterly, yearly; the RACI table; each weekly item names its evidence |
| 2. Run it | Terminal: `scripts/weekly-health-check.sh` | One line per check while it runs. It only reads, so it is safe to run on a Monday morning |
| 3. Read it | `docs/operations/weekly-health-report.md` (GitHub or VS Code preview) | The result line (FAIL/WARN/OK/SKIP counts), then one section per checklist item. Findings sort first |
| 4. A finding | Section W10 Contracts | ⚠️ "decide by ... renew, renegotiate or cancel": the notice deadline of the backup line is close. Explain the notice period: miss it and the contract renews at the old price |
| 4. A finding | Edit `docs/operations/contracts.yml`: `renewal_decision: renew (offer compared ..., 2026-12-03)`, run the check again | The row turns ✅ OK and says what was decided |
| 5. A security check | br-cl01, ADUC: add `u.it01` to **Domain Admins** | (The scenario nobody wants: someone gave themselves admin rights) |
| 5. A security check | Terminal: run the check again | W11 ❌ FAIL `members of Domain Admins: unexpected: u.it01`. The result is FAIL and the exit code is 1. Then remove `u.it01` from Domain Admins in ADUC |
| 5. A security check | (Automated proof of the same: `scripts/weekly-health-check.sh --prove-detection` → [health-detection-report.md](../operations/health-detection-report.md)) | The same FAIL, on a disabled probe account that is removed afterwards |
| 6. The evidence | GitHub: `docs/operations/health-history.md` | One row per run: when, which commit, the result and the findings. That is what an auditor, or a new IT lead, reads |

Things to say:

- *Why a script and not a checklist on paper?* A ticked box says someone meant to look. The report
  says what the machines showed, every week, the same way.
- *Why does the baseline list exact admin group members?* So adding an admin is a reviewed change,
  and an unreviewed one is caught within a week (sooner with monitoring, repo 3).
- *What does it not do?* Fix anything. Findings go to a person, with the runbook named in the plan.
