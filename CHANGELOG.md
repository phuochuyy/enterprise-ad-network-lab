# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versioning: [SemVer](https://semver.org/).

## [Unreleased]

## [1.1.0] - 2026-12-03

### Added

- Dual WAN at HQ (#42, `docs/network/dual-wan.md`):
  - ISP B, the backup line, is a Proxmox SDN simple zone in Terraform (`ispb`, 10.10.20.0/24), and hq-fw01 has a second WAN on it. The host masquerades it with the hook `scripts/host/lab-isp-b-nat` (SDN's own SNAT pins the uplink address, which changes on DHCP Wi-Fi). The Terraform role needs `SDN.Allocate`.
  - Both lines are monitored through a public address (dpinger: 1 s probes, 60 s window, down past 20 % loss or 500 ms). The gateway group `WAN_FAILOVER` (tier 1 ISP A, tier 2 ISP B) policy-routes the Internet rules, and default gateway switching moves the firewall's own traffic.
  - hq-fw01's WAN1 is a /32 with a far gateway, so the tunnel to Branch can leave a dead line (FreeBSD keeps the connected route at no carrier).
  - A monitor hook re-creates WireGuard when a line changes, so the tunnel follows HQ to the backup line; br-fw01 accepts it from both HQ addresses.
  - The role checks after boot: both gateways up, the default route on ISP A, no connected WAN route, the Internet rules policy-routed.
  - `scripts/drill.sh wan-failover` cuts the main line and measures the users' Internet and tunnel outage on failover and failback. Runbook `docs/runbooks/isp-outage.md` (what to tell users, when to call which provider) and a GUI walkthrough (`docs/demo/dual-wan.md`).
  - Found on the way: in OPNsense 26.7, a gateway group triggered on packet loss cancels default gateway switching (the route stayed on the dead line); the group triggers on "member down".
- Guest Wi-Fi (#41, `docs/network/guest-wifi.md`):
  - VLAN 70 `GUEST` on hq-fw01 (172.16.70.0/24): the Internet and nothing else (destination not RFC1918), DNS from the firewall, DHCP from the firewall for this VLAN only (Kea since #42, see Fixed; Unbound answers DNS).
  - Captive portal with a voucher database: readable codes (6 + 8 characters, no 0/O, 1/l/I or punctuation), one device per voucher, 30 min idle and 10 h hard limit.
  - The VLAN plan is checked: `opnsense_reserved_vlans` lists the VLANs the companion repo uses on the HQ trunk (iSCSI 50 and 51, live migration 60). The role refuses a firewall VLAN on one of them before every render, and `tests/firewall/test_vlan_plan.py` (CI) checks overlaps, the architecture table and the probe VLANs. The first version of this change used VLAN 50 (the iSCSI-A fabric); it never collided, because the Hyper-V VMs were off.
  - Per-guest bandwidth (10 Mbit/s down, 5 up): the role's shaper pipes take a `mask` (per source or destination address).
  - The role checks after the reboot that the portal and the guest DHCP server listen.
  - SOP for reception and IT (`docs/operations/guest-vouchers.md`) and a GUI walkthrough (`docs/demo/guest-wifi.md`).
  - `scripts/guest-wifi-test.sh`: a probe on the guest VLAN from DHCP through a voucher's whole life, with bandwidth measured against an unshaped company client. The firewall policy test gained a DHCP guest probe and its pre-login cases. Probes can take `ip: dhcp`.
- Preventive maintenance (#43, `docs/operations/`):
  - `maintenance-plan.md`: daily, weekly, monthly, quarterly and yearly checks for a two-person IT team, each with an owner, a checklist and its evidence, plus a RACI table.
  - `scripts/weekly-health-check.sh`, read-only, collects the weekly evidence from every running host against `health-baseline.yml`:
    - capacity: volumes, Proxmox storages, printer containers, DHCP scopes;
    - Active Directory: dcdiag and replication, run on each DC;
    - patch age and pending reboots;
    - required services, unexpected shutdowns and disk errors;
    - print queues, and the print server reaching each printer;
    - firewall gateways, and time against the PDC (and the PDC's own NTP source);
    - certificates, exact admin group membership, the account review, report ages and contract deadlines.

    Each row names its checklist item. The report goes to `weekly-health-report.md`, with one history row per run.
  - `--prove-detection`: a disabled probe account added to Domain Admins makes the check FAIL; the probe is then removed.
  - Contract and vendor register (`contracts.yml`, `vendor-register.md`) with notice deadlines. Unit tests for the rules, the baseline and the register run in CI (`tests/operations`). GUI walkthrough in `docs/demo/maintenance.md`.
- Client software deployment and inventory (#40, `docs/clients/`):
  - `playbooks/software.yml` (role `software`): the approved catalogue in `group_vars/workstations.yml` (Chrome, Acrobat Reader, 7-Zip, LibreOffice) is installed machine-wide and upgraded by winget, run as SYSTEM. Packages moved to `software_retired` are uninstalled. Decisions are made on winget's documented exit codes.
  - Inventory `docs/clients/software-inventory.md`, from the Uninstall registry keys of the machine and of every user profile (hives loaded when the user is not signed in). It flags unapproved software and catalogue packages that are missing.
  - CIS exception for 18.10.18.1 and 18.10.18.7 (Level 2) on the clients: they block winget for SYSTEM too. The five Level 1 App Installer items stay disabled.
  - `scripts/software-test.sh` checks install, idempotence, drift (retire and reinstall), unapproved flags (machine and per user) and the policy. Unit tests for the report run in CI (`tests/clients`). GUI walkthrough in `docs/demo/software-deployment.md`.
- Joiners and leavers (#44, `docs/identity/`):
  - `scripts/identity/Onboard-User.ps1`: the account in the site's Users OU with the groups of a job role and site from `job-roles.json` (drives and printers follow), a one-time password that must be changed, and the ticket in the description. Vietnamese names become ASCII logon names (`Trần Thị Bình` -> `binh.tran`). A privileged role needs `-ApprovedBy`, and an existing employee ID is refused. `-WhatIf` dry run.
  - `scripts/identity/Offboard-User.ps1`: records the groups and OU in the notes (the undo), disables the account, sets a random password, removes every group, and moves the account to the new `OU=Leavers`. Tier 0 accounts and a second run are refused. `-WhatIf` dry run.
  - SOPs for HR and IT, with the hardware handover and what a disabled account does not stop (open sessions, issued tickets); GUI walkthrough `docs/demo/joiners-leavers.md`.
  - `scripts/joiner-leaver-test.sh`, end to end on the lab: dry runs, the account, the first password change through the Ctrl+Alt+Del API as SYSTEM, a real logon with drives, printer and a page printed, then the leaver refused at logon. The catalog is checked against the inventory in CI (`tests/identity`).
- Printing (#39, ADR-0008, `docs/print/`): `playbooks/print.yml`, idempotent.
  - Print server on hq-fs01: Type 4 class-driver queues (isolated), shared and published in AD. Print permission per printer goes to a DL group (AGDLP, new site groups `G-Staff-HQ` and `G-Staff-Branch`). Auditing is on (event 307).
  - One printer per site in new Printers VLANs 35 and 135. The printers are emulated: unprivileged LXC containers (VMIDs 251/252, 128 MB) that accept raw 9100 jobs and record each one. Only the print server may send them jobs.
  - Users get their printers at logon without admin rights through the logon script `Connect-Printers.ps1` in `CORP-U-Printers`. GPP Shared Printer items are not used: they install the server's driver as the user, and `RestrictDriverInstallationToAdministrators=1` refuses that (measured, 0x80070005). The setting stays 1.
  - `CORP-C-PrintServer` lets the spooler run on the print server only. It is filtered to `G-PrintServers` and linked first, with a host-scoped CIS exception (`hosts:` in `cis-exceptions.yml`, honored by the baseline generator and the compliance report). It also narrows the print server's RPC range to 49100-49199, because the spooler's own port policy is ignored by Server 2022. The firewalls open 135 and that range only.
  - `CORP-C-PrintClients`: Point and Print restricted to the print server, logon script delay 0.
  - The logon test checks each user's printers and default printer, prints a test page as the user (it must arrive at the right device and appear in event 307 under the user's name), and checks that the other site's printer is refused.
  - `fw-policy-test` grows to 79 cases. New drill `scripts/drill.sh printer-offline` and runbook `docs/runbooks/printing.md`. GUI walkthrough `docs/demo/printing.md`; Print Management added to the admin tools.
- `CORP-C-WorkstationBaseline`: *Always wait for the network at logon* (`SyncForegroundPolicy=1`). Measured: without it every logon used cached credentials (type 11), so a group change took two logons to apply, and a revoked group was honored once more. The logon test asserts logon type 2.
- `lab-mem.py` and `lab-profile.sh` (companion repo) handle LXC containers as well as VMs.
- Off-site backup path for the companion repo (hyperv-ha-dr-lab #25):
  - firewall rules let only hq-bkp01 and hq-bkr01 reach br-bkr01 (172.17.20.52) on the Veeam ports 6160, 6162 and 2500-3300, through the tunnel;
  - an OPNsense traffic shaper pipe on br-fw01 caps that traffic at 200 Mbit/s and leaves AD replication and users unshaped. The role now renders `TrafficShaper` and asserts the pipe is in force;
  - SSH 22 from hq-bkp01 only, for Veeam's single-use deployment to br-bkr01 (Add-VBRLinux deploys over SSH); br-bkr01's own firewall opens 22 only during its deployment window;
  - `fw-policy-test` grows to 69 cases, with stand-in probes at the real addresses of hq-bkp01, hq-bkr01 and br-bkr01: the copy's data path from hq-bkr01, SSH from hq-bkp01 only.
- AD hardening and compliance (#33, ADR-0007, `docs/hardening/`):
  - `playbooks/hardening.yml`, idempotent:
    - AD Recycle Bin;
    - named Tier 0 admins in OU=Admin (Domain Admins, Protected Users and `PSO-Tier0-Admins` through `G-Tier0-Admins`), denied every logon type on member servers and workstations by the deny rights of those tiers' CIS GPOs;
    - Windows LAPS for the members' local Administrator (read by `DL-LAPS-Read`) and the DCs' DSRM password (Domain Admins only), encrypted in AD;
    - advanced audit policy;
    - CIS baseline GPOs: registry settings generated from the CIS finding list minus the exception register, plus user rights and account settings (one owner GPO per right; the DC GPO is linked ahead of the Default Domain Controllers Policy).
  - `scripts/hardening-test.sh` proves each control on the live lab.
  - `playbooks/compliance.yml`: CIS-aligned scan with HardeningKitty (MIT, pinned, SHA-256 verified). The report shows the pass and compliant % per host; every accepted deviation is justified in `docs/hardening/cis-exceptions.yml`.
- Admin workstation `playbooks/admin-tools.yml`: RSAT and the Hyper-V tools on br-cl01, run as SYSTEM because DISM fails in a WinRM logon. Walkthrough: `docs/demo/ad-and-network.md`.
- Ring-based patch pipeline (#34, `docs/patching/`):
  - rings pilot -> branch DC -> HQ;
  - health gates on every DC for every host;
  - Proxmox snapshots for non-DC hosts;
  - per-host records and a report;
  - `scripts/patch-gate-test.sh` proves that a failed gate stops the rollout.
  - First run: every Windows Server host moved from 20348.587 to 20348.2113, and the client to 26100.9974.
- Memory overcommit by design (#32, ADR-0006, `docs/host/memory.md`):
  - A budget of RAM minus 2 GB plus 50% of disk swap.
  - `scripts/host/lab-mem.py` (`budget`, `preflight`, `watch`, `report`, `pressure`), with unit tests in CI (`python-unit`).
  - Host config templates for ksmtuned, zram and sysctl.
- Ballooning floors for the non-Tier-0 VMs: hq-fs01 1536 MB, hq-lnx01 512 MB, br-cl01 2048 MB.
- zram A/B on the 12-VM profile (ADR-0006, now Accepted): disk swap 63.8% without zram, 30.3% with it. zram is part of the host baseline.
- `lab-mem.py`:
  - `preflight --extra-mb` (VMs a test will create);
  - the guardrail limits **disk** swap;
  - the budget counts zram at a 2:1 ratio (27.9 GB).
- `test-all.sh` refuses to start when its probes would not fit, records host memory (`docs/capacity/test-all.md`) and logs the memory pressure before each suite.

### Changed

- `scripts/test-all.sh` is the whole release check: every test suite and drill (17 entries), the CIS compliance scan, the weekly health check and its detection proof. The drills run last, hq-dc01's last of all. At most 3 probe clones at a time (`TF_CLI_ARGS_apply=-parallelism=3`).
- The compliance report fails (exit 1) when a host has an open finding or no scan result, so it gates the release.
- README lists the hardening and patching work and their tests. The architecture's resource budget is the real sizing (balloon floors, printers, probes) against the 27.9 GB budget of ADR-0006.
- Ansible and the tests reach member servers and clients as `CORP\Administrator`, because LAPS owns the local Administrator. `domain_member` falls back to the template's local account only before the join.
- Both DCs ran on the Private network profile (NLA starts before AD DS), so their Domain firewall profile was not in force. They now expect the domain at boot (`AlwaysExpectDomainController`).
- GPO replication convergence moved to `gpo_baseline/tasks/converge.yml`, where other roles can reuse it.
- hq-dc01 right-sized from 2560 to 2048 MB, the same as br-dc01 (measured commit about 1.4 GB).
- Module `pve-vm`: `started` applies at creation only (`ignore_changes`), so an apply never starts VMs that a RAM profile stopped.

### Fixed

- hq-lnx01's sssd went offline when hq-dc01 died, although br-dc01 was up (dc-failure drill, found by the v1.1.0 release check). Its DNS timeouts (1 s per server, 3 s per operation) were shorter than systemd-resolved's move to the second DC (5.1 s measured); they are now 7 s, 8 s and 12 s.
- `test-all.sh` refuses to start with more than 512 MB of disk swap in use or zram more than half full: the first v1.1.0 release check began with zram full of old pages and failed the memory guardrail (disk swap 53 %).
- hq-fw01's gateway monitor (#42) cut the lab's admin sessions. A Wi-Fi blip on the host marked ISP A down, and OPNsense killed every state with that gateway: the admin host's WAN rules carried `reply-to 10.10.10.1`, the same address. WinRM commands to hq-dc01 then hung for 150 s (patch gate and joiner-leaver tests, v1.1.0 release check). The admin host's rules no longer set reply-to (`reply_to: false`), and the wan-failover drill checks that an SSH session opened before the cut still answers after failback.
- hq-fw01's gateway monitor flapped on short bursts of loss. With a 20 s window, 4 lost probes made a line down; the host's uplink lost about 8 % in bursts, so both lines went down together about once a minute, their states were killed and every WireGuard tunnel restarted (policy test VPN path, guest test Internet cases, v1.1.0 release check). The window is now 60 s (OPNsense's default), and `50-wireguard-rebind` restarts WireGuard only when the default route moved.
- Members and clients could stay on the Private network profile when they booted before the DCs answered (hq-fs01, v1.1.0 release check). Like the DCs, they now expect a domain controller at boot (`AlwaysExpectDomainController`), so the Domain firewall profile is in force.
- The TCP traceroute of the policy test tries each hop three times. One lost SYN read as `* > * > * > * > * > 172.16.10.50` on a two-hop VPN path.
- The test wrappers (fw-policy, dhcp-failover, fs-access, guest-wifi) stop when `terraform apply` fails. Piped into `grep ... || true`, a failed clone went unnoticed and the test waited 10 min for a probe that was never started (#42).
- Guest Wi-Fi lost DHCP after any WAN link event (#41, found by the dual WAN drill, #42). OPNsense restarts dnsmasq on a link event, and dnsmasq binds DHCP to `*:67`, which fails while the Users VLAN's relay holds `172.16.30.1:67`; only boot order had hidden it. Guest DHCP now runs on Kea, bound to the guest address. The role checks that Kea listens there, and the wan-failover drill checks it after failback.
- `playbooks/admin-tools.yml`: its comment said it ran as SYSTEM, but `ansible_become_user` in group_vars wins over a play's `become_user`, so it runs as the domain admin (measured). The comment now says so.

## [1.0.0] - 2026-11-29

First release: the two-site lab complete (milestones M0 to M3), every area proven by an automated test or drill against the live lab.

### Added

- Runbooks (`docs/runbooks/`): DC failure, VPN down, DHCP exhaustion - detection, impact, recovery, verification
- Runbook drills `scripts/drill.sh dc-failure|vpn-down` (`tests/drills/run.py`): a real failure on the live lab, what keeps working, the detection signals, automatic restore and measured recovery; reports in `docs/runbooks/drills/`
- `tests/lib/remote.py`: WinRM and SSH helpers shared by the tests and drills
- README: what is built, the evidence table, how to rebuild from scratch
- Terraform module `pve-vm` (clone or ISO install, OVMF/TPM, cloud-init) with 6 mocked-provider unit tests
- Lab environment `terraform/envs/lab`: VLAN-aware site trunks `vmbr10` (HQ) and `vmbr20` (Branch)
- `scripts/tf.sh`: runs Terraform with the API token loaded from a chmod-600 file
- CI job `terraform-test`
- Repository bootstrap: pre-commit (gitleaks, terraform, yamllint, markdownlint, shellcheck), CI lint workflow
- Issue / PR templates, including an incident (RCA) template
- Evidence capture scripts: `scripts/media/shot.sh`, `rec.sh`, `cast.sh`
- ADR-0001 (record decisions), ADR-0002 (platform and tooling)
- Network & IP design (`docs/architecture.md`) and ADR-0003 (addressing, naming, AD domain name)
- Packer Windows templates (Server 2022 Core/Desktop, Windows 11) with cloudbase-init and WinRM HTTPS on first boot
- `pve-vm`: configdrive2 and user-less cloud-init for Windows clones
- `scripts/smoke-test.sh`: clone-boot-verify acceptance test for templates (env `terraform/envs/template-smoke`)
- `scripts/diag/win-offline-logs.sh`: read-only Setup/cloudbase-init log pull from a stopped VM's disk
- Lint hook `check-unattend`: answer-file command lengths within Windows Setup limits
- OPNsense template `tpl-opnsense-26.7` (Packer, unattended install from the stock DVD, QEMU guest agent)
- Site firewalls `hq-fw01` / `br-fw01`: VLANs 10/20/30/40 (HQ) and 120/130 (Branch), deny-by-default rules, config as code (Ansible role `opnsense`, ADR-0004)
- Sanitized exports of the running firewall configs (`docs/network/opnsense/`, `scripts/opnsense-sanitize.py`)
- CI: `packer-validate` for OPNsense, `ansible-lint` (production profile)
- Ubuntu 24.04 template `tpl-ubuntu-2404` with qemu-guest-agent (Packer `proxmox-clone` of the Terraform-imported cloud image `base-ubuntu-2404-cloudimg`)
- `scripts/smoke-test.sh linux`: cloud-init hostname/IP/SSH key, cloud-init done, guest agent answering the Proxmox API
- WireGuard site-to-site HQ <-> Branch (routed, PSK) and remote-access VPN for admins on hq-fw01 (ADR-0005); handshake asserted on every converge; `scripts/lab-secrets.sh` for keys
- AD DS forest `corp.huylab.internal`: hq-dc01 (HQ, all FSMO) and br-dc01 (BRANCH) via Terraform + Ansible role `ad_ds` - Sites and Services, DNS forwarders and reverse zones, PDC time from the firewall, OU design (tiered admin, per-site, AGDLP); health gates (dcdiag, SYSVOL, repadmin) and `docs/ad/health-report.md`
- DHCP failover (load balance 50/50) on hq-dc01/br-dc01 for the HQ and Branch Users scopes (role `dhcp`), DHCP relay to both DCs on both firewalls; `scripts/dhcp-failover-test.sh` proves either DC can go down (42/42, `docs/dhcp/failover-test-report.md`)
- File server hq-fs01 (data volume, shares with ABE) and domain DFS namespace `\\corp.huylab.internal\Shares`; AGDLP groups and test users (roles `domain_member`, `ad_identities`, `file_server`); `scripts/fs-access-test.sh` proves visibility and read/write per user from both sites (16/16)
- GPO baseline (role `gpo_baseline`): domain password/lockout policy, GPP drive maps with item-level targeting (`CORP-U-DriveMaps`), workstation baseline (`CORP-C-WorkstationBaseline`: removable storage denied, no first-logon screens), replication-convergence gate
- Windows 11 client br-cl01 (fixed MAC + DHCP reservation, domain-joined); `scripts/gpo-logon-test.sh`: real interactive logons, drive maps per user, lockout after 5 bad passwords
- `pve-vm`: optional fixed `mac_address` per NIC (2 new unit tests)
- Linux member server hq-lnx01 (Ubuntu 24.04) joined with realmd/sssd (role `linux_domain_member`, `playbooks/linux.yml`): logon and sudo by AD group (DL-LNX-Logon, DL-LNX-Sudo), time from the DCs, DNS self-registration; `scripts/linux-join-test.sh`: real SSH logons with the AD password, sudo per group, Kerberos SSO to SSH (GSSAPI) and to an SMB share on hq-fs01 (`docs/linux/join-test-report.md`)
- `tests/lib/pve.py`: Proxmox API helpers shared by the lab tests
- `scripts/host/lab-routes`: host routes into the site supernets via the firewall WANs (ifupdown hook)
- Firewall policy test (`scripts/fw-policy-test.sh`, `tests/firewall/policy.yml`): 58 cases: inter-VLAN, cross-site over the tunnel, WAN exposure, remote-access VPN, TCP traceroute through the tunnel; real traffic from probe VMs, report in `docs/network/policy-test-report.md`

### Fixed

- Windows clones hung at first boot: the specialize pass rejected the answer file (inline command over the 259-char `Path` limit) - see [RCA](docs/rca/2026-11-28-ws2022-clone-hang.md)
- Windows clones kept a `WIN-XXXX` name: hostname is now read from Proxmox user_data
- Windows DHCP clones kept the template's build address (Manual, DHCP off): in specialize neither the NetTCPIP cmdlets nor netsh can change it, so the reset now writes the TCP/IP interface registry; found on the first DHCP clone, br-cl01
- DHCP reservations were deleted and re-added on every run after the client took its lease: the server rewrites the reservation name with the client's FQDN; only the host part is compared now
- `pve-vm`: an empty cloud-init `dns` block showed as a change on every plan for DHCP clients; it is now only written when DNS is set (unit test)
- Windows 11 clones unreachable: WinRM delayed start, Public network profile, and OOBE renaming the machine to `DESKTOP-XXXX`
- `linux_domain_member`: sssd stayed down after a failed restart (the handler only runs on a config change) - the role now also ensures sssd is running; `sssd-dbus` added for the InfoPipe responder that `sssctl domain-status` needs
