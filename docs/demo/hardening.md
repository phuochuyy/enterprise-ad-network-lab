# Walkthrough: a hardened forest, proven

About 8 minutes, recorded one window at a time. What it shows: each control as an admin sees it
in the usual tools, then the evidence that it holds. A rule never only exists on paper.

br-cl01 stands in for a privileged access workstation here: in production, Tier 0 tools run
from a dedicated PAW, never from a user's client.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The model | **Active Directory Users and Computers** on br-cl01 (RSAT) | OU=Admin: `t0.admin01`, `G-Tier0-Admins`. Its *Member Of* tab: Domain Admins and Protected Users, through the group only |
| 2. Tier 0 stays up | Proxmox console of **br-cl01**: sign in as `CORP\t0.admin01` | *The sign-in method you're trying to use isn't allowed*. Then sign in as `u.it01`: it works |
| 3. Why | **Event Viewer** on br-cl01 → Security, filter on ID **4625** | The refusal: *Logon Type 2*, status `0xC000015B` (logon type not granted) |
| 4. Banner | Proxmox console of **hq-fs01** | The logon banner *CORP - authorised use only* before the sign-in prompt |
| 5. LAPS | ADUC → Computers → **hq-fs01** → **LAPS** tab | The password, its expiry, *Encrypted*. Click **Expire now**; after `gpupdate` on hq-fs01 the password and timestamp change |
| 6. LAPS for DCs | ADUC → Domain Controllers → **br-dc01** → **LAPS** tab | The DSRM password, decryptable by Domain Admins only |
| 7. Who may read | PowerShell on br-cl01 as `u.finance01`: `Get-LapsADPassword hq-fs01` | Nothing comes back: only `DL-LAPS-Read` (IT) reads LAPS passwords |
| 8. Recycle Bin | **Active Directory Administrative Center** → *Deleted Objects* | Delete `u.demo01`, then **Restore**: back in its OU, same SID, groups intact |
| 9. Policy | **Group Policy Management** | The GPOs `CORP-C-CIS-*`, `CORP-C-LAPS*`, `CORP-C-AuditPolicy`. On the *Domain Controllers* OU, `CORP-C-CIS-DomainControllers` is at link order **1**, ahead of the default policy |
| 10. Measured | Terminal: `scripts/ansible.sh playbooks/compliance.yml`, then GitHub `docs/hardening/compliance-report.md` | Pass % per host before → after; each accepted exception with its reason |
| 11. Proof | GitHub: `docs/hardening/test-report.md` | Every control with the observation that proves it |

Say in scene 2: "Tier 0 credentials never touch a lower tier. If this client is compromised,
there is no domain admin password or ticket in its memory to steal."

Say in scene 10: "Not every finding is fixed. The ones that stay are written down with the
reason, for example WinRM, because it is how this estate is managed. An auditor reads the
register, not my memory."
