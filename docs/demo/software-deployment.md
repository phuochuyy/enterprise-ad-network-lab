# Walkthrough: standard software on every PC (issue #40)

About 5 minutes, one window at a time. It shows [docs/clients/README.md](../clients/README.md)
the way an admin works with it: the catalogue is a reviewed file, one command applies it, and
the PC and the inventory show the result.

Before you record:

- Run the `ad-lab` profile (`hyperv-ha-dr-lab/scripts/lab-profile.sh ad-lab`).
- Run `scripts/ansible.sh playbooks/software.yml` once beforehand, so the downloads (about 1 GB)
  are not part of the video.
- Have br-cl01's console open in the Proxmox UI, signed in as `CORP\u.sales01` (a standard user).

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The catalogue | GitHub (or VS Code): `ansible/inventory/group_vars/workstations.yml` | Four programs, each with its winget id and why it is standard. A new program is a pull request, with an approver |
| 2. The PC | br-cl01: **Settings → Apps → Installed apps**, search "Chrome", "Acrobat", "7-Zip", "LibreOffice" | Each is installed for all users, with its version. Nobody installed them by hand |
| 2. The PC | Start menu: open LibreOffice Calc, then a PDF in Acrobat Reader | They work for a standard user |
| 3. A user tries | As `u.sales01`, run any downloaded installer that needs admin rights | Windows refuses at once: there is no prompt for an admin password (CIS: elevation requests from standard users are denied automatically, `ConsentPromptBehaviorUser` = 0). Machine-wide installs stay with IT, which is the compensating control of the CIS exception |
| 4. Retire a program | Terminal on the admin host: move 7-Zip to `software_retired` (in a branch), then `scripts/ansible.sh playbooks/software.yml` | The "Changes" line: `removed 7zip.7zip` |
| 4. Retire a program | br-cl01: **Installed apps**, search "7-Zip" | Gone. Put it back in the catalogue and run again: `installed 7zip.7zip` |
| 5. The inventory | GitHub: `docs/clients/software-inventory.md` | Compliance row per PC: each catalogue program with ✅ and its version, "Unapproved: none". The full list below, with the status of each program |
| 6. Proof | GitHub README | `scripts/software-test.sh`: install, idempotence, retire and reinstall, unapproved flag |

Things to say:

- *Why not let everyone install from the Store or the web?* Every program is attack surface and a
  licence question. The catalogue says what is supported, and the inventory shows exceptions.
- *Why always the latest version?* Browsers and PDF readers get security fixes every few weeks. The
  pilot PC sees a new version first.
- *Why is unapproved software not removed automatically?* An unreviewed uninstall can break someone's
  work. The report makes it visible, and a person decides.
