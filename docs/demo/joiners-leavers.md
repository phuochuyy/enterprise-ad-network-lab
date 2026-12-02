# Walkthrough: a joiner and a leaver (issue #44)

About 5 minutes, one window at a time, on **br-cl01** (RSAT: `scripts/ansible.sh playbooks/admin-tools.yml`).
It shows the SOPs ([onboarding](../identity/onboarding.md), [offboarding](../identity/offboarding.md))
done the way an admin does them: the script for the change, the consoles to check the result.

Before you record:

- Run the `ad-lab` profile (`hyperv-ha-dr-lab/scripts/lab-profile.sh ad-lab`).
- Copy `scripts/identity/` to the admin workstation (for example `C:\Tools\identity`).
- Sign in to br-cl01 as a domain admin (`CORP\Administrator`, `admin_password` in
  `~/.config/lab/secrets.json`). In production this is a delegated helpdesk account on a PAW;
  say so.
- Afterwards, delete the demo user (`Remove-ADUser binh.tran`), or the next run gets `binh.tran2`.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The request | The ticket (any text editor): HR-1042, Trần Thị Bình, Branch, Sales, start date | The SOP's request fields. Nothing about drives or printers: the role decides |
| 2. Dry run | PowerShell: `.\Onboard-User.ps1 -GivenName 'Thị Bình' -Surname 'Trần' -Site Branch -JobRole Sales -Ticket HR-1042 -WhatIf` | The "What if" lines: OU, logon name `binh.tran` (no marks), groups `G-Staff-Branch`, `G-Sales`. Nothing created yet |
| 2. Dry run | The same with `-JobRole IT` | Refused: a privileged role needs `-ApprovedBy` |
| 3. Create | The same without `-WhatIf` | The output object. Explain the one-time password: shown once, handed over in person |
| 3. Create | **ADUC** → `CORP\Branch\Users` → binh.tran → General / Account / Member Of | Display name *Trần Thị Bình*; "User must change password at next logon"; groups from the role and site only; description *Joined ... - HR-1042* |
| 4. First day | Sign out; sign in as `binh.tran` with the one-time password | Windows asks for a new password. Then the desktop |
| 4. First day | File Explorer; Settings → Printers & scanners | `P:` and `S:` mapped; BR-PRN01 present and default. Nobody configured anything for this user |
| 5. Leaver | Sign out; back as the admin. `.\Offboard-User.ps1 -Identity binh.tran -Ticket HR-1077 -WhatIf`, then without `-WhatIf` | The four steps: record groups, disable, remove groups, move |
| 5. Leaver | ADUC → `CORP\Leavers` → binh.tran → Telephones/Notes (`info`) and Member Of | Disabled (down arrow); the notes list the former groups and OU (the undo); Member Of: Domain Users only |
| 5. Leaver | Sign out; try to sign in as `binh.tran` | "Your account has been disabled" |
| 6. Proof | GitHub README | `scripts/joiner-leaver-test.sh`: every step above, automated, with the report |

Things to say:

- *Why a script and not ADUC "Copy user"?* Copying copies the other person's exceptions. The role
  catalog is reviewed, and CI checks it against the inventory.
- *Why disable, not delete?* Audit trail and file ownership keep a name, and a mistake can be
  undone. Deletion comes after 90 days, and the Recycle Bin is the second net.
- *What does a disabled account not stop?* A session that is already open, and Kerberos tickets
  already issued (up to 10 h). That is why the SOP signs the person out and, for a dismissal,
  resets the password again.
