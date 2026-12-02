# Client software: deployment and inventory (issue #40)

Standard software reaches every PC without anyone visiting a desk, and IT can answer
"what is installed where, at which version, and what should not be there" from a report that is
regenerated from the machines, not from memory.

| | |
| --- | --- |
| Catalogue | `software_catalog` in [group_vars/workstations.yml](../../ansible/inventory/group_vars/workstations.yml): the winget id, the reason, and how the program shows in "Apps" |
| Deployment | `scripts/ansible.sh playbooks/software.yml` (role `software`): winget as SYSTEM, machine-wide |
| Inventory | [software-inventory.md](software-inventory.md), written by the same playbook |
| Proof | `scripts/software-test.sh` → [software-test-report.md](software-test-report.md) |
| Walkthrough | [docs/demo/software-deployment.md](../demo/software-deployment.md) |

## The catalogue

| Program | Why it is standard |
| --- | --- |
| Google Chrome | Browser for the web applications. Edge stays (part of Windows) |
| Adobe Acrobat Reader | PDFs: delivery notes, drawings, supplier documents |
| 7-Zip | Archives from suppliers |
| LibreOffice | Opens Office documents and spreadsheets (no Microsoft 365 licence in the lab) |

Every run installs what is missing and **upgrades to the vendor's latest version**. Browsers and
readers are the most attacked programs on a PC, and a pinned old version is a known hole.
The pilot patch ring (br-cl01, [docs/patching](../patching/README.md)) is where a bad version
shows first.

A request for new software is a change to the catalogue: winget id, reason, approver in the pull
request. Nobody installs it by hand on one PC.

## Lifecycle

| Change | What to do | What the next run does |
| --- | --- | --- |
| Approve a program | Add it to `software_catalog` | Installs it on every client |
| A new version is out | Nothing | Upgrades it (`winget upgrade`) |
| Retire a program | Move its entry to `software_retired` | Uninstalls it everywhere. Leave it listed until the inventory shows it gone from every machine |
| A program is found that nobody approved | The inventory flags it **⚠️ unapproved** | Nothing automatic: IT asks who installed it and why, then either approves it (catalogue) or removes it |

Unapproved programs are not removed automatically on purpose: an uninstall that nobody reviewed
can break someone's work (a supplier's tool, a driver utility). The report makes them visible.

## Design decisions

- **winget, not hand-written download URLs.** The community repository is maintained, versioned and
  carries each installer's SHA-256, which winget verifies. It is the same tool a technician uses
  interactively. A package that needs a licence key or a private installer would use
  `ansible.windows.win_package` from the file server instead.
- **Exit codes, not text.** winget's text output is localized and has progress spinners; the role
  decides on the [documented return codes](https://github.com/microsoft/winget-cli/blob/master/doc/windows/package-manager/winget/returnCodes.md)
  (`0x8A150014` not installed, `0x8A15002B` no upgrade).
- **As SYSTEM.** Machine-wide installs need admin rights and must not depend on a user profile.
- **Inventory from the Uninstall registry keys**, the source "Apps" and inventory agents read
  (GLPI's agent in repo 3 too). It sees software installed by any means, not only by winget:
  machine-wide, and **per user**. A standard user can install some programs for themselves without
  admin rights (`winget install --scope user`, many installers). Those land in the user's own
  registry hive, so the role reads every profile's hive too, loading it when the user is not
  signed in.

## CIS: winget is allowed on the clients (accepted exception)

The client CIS baseline disables App Installer (18.10.18.1) and the winget command line
(18.10.18.7), both **Level 2**. Either one blocks winget for every account, SYSTEM included
(measured: `0x8A15003A`, "disabled by Group Policy"). Both are accepted exceptions in
[cis-exceptions.yml](../hardening/cis-exceptions.yml), with these compensating controls:

- Users are not local administrators, and their elevation requests are denied without a prompt
  (CIS, `ConsentPromptBehaviorUser` = 0), so machine-wide installs stay with IT.
- The five Level 1 App Installer items stay disabled: hash override, local archive malware scan
  override, Store certificate pinning bypass, the `ms-appinstaller` protocol, experimental features.
  The software test checks them.
- The inventory flags anything outside the catalogue, including what a user installed for
  themselves. That is the residual risk of allowing winget, and it was there before: a user can
  run a per-user installer from the browser just as well.

## Measured while building it

- First run on br-cl01: the four packages (about 1 GB of downloads) installed in about 15 minutes.
  A run with nothing to change takes about 20 seconds.
- `winget.exe` as SYSTEM exits with `0xC0000135` (DLL not found). It is an MSIX app, and its C++
  runtime (the `Microsoft.VCLibs.140.00.UWPDesktop` framework) is only on the path of users who have
  App Installer registered. The role puts that folder first on `PATH`, and calls `winget.exe` by
  its path because SYSTEM has no execution alias for it.
- `become_user: SYSTEM` on a play did nothing: `ansible_become_user` in group_vars wins over the
  play keyword (`whoami` = `corp\administrator`). The playbook sets `ansible_become_user` in the
  play's `vars`, which win over group_vars. `playbooks/admin-tools.yml` had the same comment and
  was corrected: it runs as the domain admin, which works because runas gives a full logon.
