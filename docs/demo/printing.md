# Walkthrough: printing with the admin tools (issue #39)

About 5 minutes. It uses the consoles an admin uses for printing, from **br-cl01**: Print
Management, Active Directory Users and Computers, Group Policy Management (RSAT,
`scripts/ansible.sh playbooks/admin-tools.yml`), plus the OPNsense GUI. Design and the reasons
behind it: [docs/print/README.md](../print/README.md).

Before you record:

- Run the `ad-lab` profile (`hyperv-ha-dr-lab/scripts/lab-profile.sh ad-lab`). It includes the two
  printer containers (251 hq-prn01, 252 br-prn01).
- Passwords are in `~/.config/lab/secrets.json`: `admin_password` for `CORP\Administrator`,
  `ad_test_user_password` for the `u.*` users.
- To show the jobs arriving, keep a terminal open on the admin host:
  `ssh -i ~/.config/lab/id_ed25519 root@172.17.35.50 tail -f /var/lib/print-device/jobs.log`.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The queues | br-cl01 → **Print Management** → add server `hq-fs01` → Printers | HQ-PRN01 and BR-PRN01: driver *Microsoft PCL6 Class Driver*, port `IP_172.16.35.50` / `IP_172.17.35.50`, shared and listed in the directory |
| 1. The queues | HQ-PRN01 → Properties → **Security** | Print for `DL-PRN-HQ-PRN01-Print` only. No *Everyone* (AGDLP: users → G group → DL group → permission) |
| 1. The queues | Drivers → PCL6 Class Driver | Driver isolation: **Isolated** (a crash takes down its own host process, not the spooler) |
| 2. Who gets what | **ADUC** → `CORP\Groups\Resources` → `DL-PRN-BR-PRN01-Print` → Members | `G-Staff-Branch`, `G-Management` |
| 2. Who gets what | ADUC → Find → Printers | Both printers, with location (published in AD) |
| 3. Policy | **Group Policy Management** → `CORP-C-PrintServer` | Scope: security filtering `G-PrintServers` only; link order 1 on HQ Servers (wins over the CIS GPO, which keeps the spooler off on every other server) |
| 3. Policy | `CORP-C-PrintClients` → Settings | Point and Print: users may connect to `hq-fs01` only; package Point and Print: the same server |
| 3. Policy | `CORP-U-Printers` → Settings → Scripts (Logon) | `Connect-Printers.ps1`. Explain why not GPP: it installs the server's driver as the user, which the hardening refuses |
| 4. A user prints | Sign out, sign in as `CORP\u.sales01` → **Settings → Printers & scanners** | BR-PRN01 present and default; HQ-PRN01 absent |
| 4. A user prints | Notepad → Print → BR-PRN01 | A new line in the `jobs.log` terminal, sent from `172.16.20.21` (the server, never the client) |
| 4. A user prints | Print Management → hq-fs01 → **Custom Filters → All Printers**; Event Viewer on hq-fs01 (`eventvwr` → connect to hq-fs01) → PrintService/Operational | Event 307: *owned by u.sales01 ... printed on BR-PRN01* |
| 4. A user prints | Settings → Add device → `\\hq-fs01.corp.huylab.internal\HQ-PRN01` | Refused: u.sales01 has no print permission on the HQ printer |
| 5. Segmentation | OPNsense `https://10.10.10.11` → Interfaces → Overview; Firewall → Rules → **PRINTERS** | VLAN 35; printers may reach DNS/NTP and the internet, nothing internal |
| 5. Segmentation | Firewall → Rules → SERVERS | Only `FILESERVERS` may send 9100 to the printers |
| 6. Proof | GitHub README | Logon test report (printing checks per user), firewall policy cases, the printer-offline drill |

Things to say:

- *Why are users not admins, and still get printers?* Type 4 class driver plus the standard
  connection API: nothing is installed. `RestrictDriverInstallationToAdministrators` stays 1
  (PrintNightmare).
- *Why one print server?* Central ACL, audit (event 307) and driver control. Its single point
  of failure is a known limit, in the design doc.
