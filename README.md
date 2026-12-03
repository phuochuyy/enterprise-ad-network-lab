# enterprise-ad-network-lab

A two-site enterprise infrastructure (HQ + Branch) built entirely as code on one Proxmox VE host:

- a segmented network behind OPNsense firewalls, and a site-to-site WireGuard VPN;
- Active Directory across two sites, with DHCP failover;
- DFS file services with AGDLP permissions and a Group Policy baseline;
- Windows and Linux domain members.

Every claim below is backed by an **automated test or drill that runs against the live lab** and
commits its report. There are no screenshots.

## What is built

| Area | What | Code |
| --- | --- | --- |
| Images | Packer golden templates: Windows Server 2022 Core/Desktop, Windows 11, Ubuntu 24.04, OPNsense 26.7. Every template is accepted by a clone-boot-verify smoke test | `packer/`, `scripts/smoke-test.sh` |
| VMs | Terraform module `pve-vm` (unit-tested), lab environment with VLAN-aware site trunks | `terraform/` |
| Network | hq-fw01 / br-fw01: VLANs per site, deny-by-default rules, config as code, sanitized exports | role `opnsense`, [ADR-0004](docs/adr/0004-firewall-config-as-code.md) |
| VPN | Site-to-site WireGuard (PSK) and remote access for admins | [ADR-0005](docs/adr/0005-site-to-site-and-remote-access-vpn.md) |
| Dual WAN | HQ has a backup line (ISP B): both lines monitored through public addresses, a gateway group moves users' Internet and the firewall's default route to the backup line when the main one is down, the site-to-site tunnel follows, automatic failback; ISP outage runbook | [design](docs/network/dual-wan.md), [runbook](docs/runbooks/isp-outage.md), [walkthrough](docs/demo/dual-wan.md) |
| Guest Wi-Fi | VLAN 70 on hq-fw01: Internet only (every private address denied), captive portal with readable vouchers that expire, DHCP from the firewall, 10/5 Mbit/s per guest, voucher SOP for reception | [design](docs/network/guest-wifi.md), [SOP](docs/operations/guest-vouchers.md) |
| Identity | Forest `corp.huylab.internal`: hq-dc01 (HQ) and br-dc01 (Branch), sites and subnets, AD-integrated DNS, tiered OUs, health gates | role `ad_ds` |
| DHCP | Load-balance failover pair on both DCs, relay on both firewalls, reservations | role `dhcp` |
| Files | hq-fs01: domain DFS namespace `\\corp.huylab.internal\Shares`, access-based enumeration, AGDLP groups | roles `ad_identities`, `file_server` |
| Preventive maintenance | Daily/weekly/monthly/quarterly/yearly plan with RACI; a read-only weekly health check produces the evidence (capacity, AD, patching, services, printing, firewalls, time, certificates, admin group drift, contracts); contract and vendor register with notice deadlines | [plan](docs/operations/maintenance-plan.md), `scripts/weekly-health-check.sh` |
| Client software | An approved catalogue as code, installed machine-wide and kept at the latest version by winget (as SYSTEM); a retired package is uninstalled on the next run; inventory of every PC, machine-wide and per user, with unapproved software flagged | `playbooks/software.yml`, [design](docs/clients/README.md), [inventory](docs/clients/software-inventory.md) |
| Joiners and leavers | `Onboard-User.ps1` / `Offboard-User.ps1` with dry run: account from a reviewed role catalog (groups only, so drives and printers follow), Vietnamese names to ASCII logon names, disable-record-remove-move for leavers, SOPs for HR and IT | `scripts/identity/`, [SOPs](docs/identity/onboarding.md) |
| Printing | hq-fs01 print server, one printer per site in its own Printers VLAN (emulated, LXC), per-group print permission, printers at logon with no driver installs by users (`RestrictDriverInstallationToAdministrators` stays 1) | roles `print_server`, `print_policy`, `print_device`, [design](docs/print/README.md), [ADR-0008](docs/adr/0008-printing-without-user-driver-installs.md) |
| Hardening | Tiered admin model (named Tier 0 admins in Protected Users, their own password policy, denied logon on lower tiers), Windows LAPS on members and for DSRM on the DCs, AD Recycle Bin, advanced audit policy; CIS-aligned GPOs per tier, scanned on every Windows host, each deviation a justified exception | roles `ad_hardening`, `cis_baseline`, `cis_scan`, [hardening](docs/hardening/README.md), [ADR-0007](docs/adr/0007-tiered-admin-and-automation-identity.md) |
| Patching | Windows and Linux patched in rings (pilot, Branch DC, HQ), one host at a time, with a health gate before and after each host: a failure stops the rollout before the next host | role `patch`, `scripts/patch.sh`, [patching](docs/patching/README.md) |
| Policy | Password and lockout policy, GPP drive maps per group, workstation baseline, replication-convergence gate | role `gpo_baseline` |
| Clients | br-cl01 (Windows 11, DHCP reservation); hq-lnx01 (Ubuntu, realmd/sssd, sudo by AD group, Kerberos SSO) | roles `domain_member`, `linux_domain_member` |

Design: [architecture, IP plan and resource budget](docs/architecture.md),
[decision records](docs/adr/).

## Evidence

| Test | What it proves | Result | Report |
| --- | --- | --- | --- |
| `scripts/fw-policy-test.sh` | Real traffic from probe VMs: inter-VLAN rules, cross-site over the tunnel, the off-site backup path, printers reachable only from the print server, guest Wi-Fi before login, remote-access VPN, traceroute through the tunnel | 92/92 | [policy-test-report](docs/network/policy-test-report.md) |
| `scripts/guest-wifi-test.sh` | A guest probe through DHCP and the captive portal: redirected and offline before login, a wrong voucher refused, Internet after login but still no DC, file server, firewall, printer or Branch, per-guest bandwidth against an unshaped client, logout and voucher expiry | 25/25 | [guest-wifi-test-report](docs/network/guest-wifi-test-report.md) |
| `scripts/hardening-test.sh` | Each hardening control on the live lab: a deleted user restored with its SID and groups, Tier 0 logons refused where they must be, the Tier 0 password policy, LAPS rotation and who can read it, the audit policy | 61/61 | [test-report](docs/hardening/test-report.md) |
| `playbooks/compliance.yml` | CIS-aligned scan (HardeningKitty) of every Windows host; fails on any deviation that is not a justified exception | 0 open, 96–97 % pass | [compliance-report](docs/hardening/compliance-report.md) |
| `scripts/patch-gate-test.sh` | A failed health gate (injected on br-dc01) stops the rollout before the next host, in a dry run of every ring | 6/6 | [gate-test-report](docs/patching/gate-test-report.md) |
| `playbooks/ad.yml` gates | dcdiag, SYSVOL, replication, DC locator, topology | pass | [health-report](docs/ad/health-report.md) |
| `scripts/dhcp-failover-test.sh` | Clients lease from both sites with either DC shut down, then recovery | 42/42 | [failover-test-report](docs/dhcp/failover-test-report.md) |
| `scripts/fs-access-test.sh` | Real domain users over SMB 3 from both sites: what ABE shows, read and write per share | 16/16 | [access-test-report](docs/fileserver/access-test-report.md) |
| `scripts/gpo-logon-test.sh` | Real interactive Windows logons (authenticated by a DC, not cached): exact drive maps and printers per user, a test page printed as the user reaching the right device and the audit log, the other site's printer refused, computer baseline, password policy, lockout across sites | 50/50 | [logon-test-report](docs/gpo/logon-test-report.md) |
| `scripts/weekly-health-check.sh` | Weekly health check of every running host against `docs/operations/health-baseline.yml`; `--prove-detection`: an unexpected Domain Admin makes it FAIL | 0 FAIL, 4 WARN, 84 OK; detection 5/5 | [weekly-health-report](docs/operations/weekly-health-report.md), [detection](docs/operations/health-detection-report.md) |
| `scripts/software-test.sh` | The catalogue installed on br-cl01, second run changes nothing, a retired package removed then reinstalled, unapproved software (machine and per user) flagged, CIS App Installer protections still on | 14/14 | [software-test-report](docs/clients/software-test-report.md) |
| `scripts/joiner-leaver-test.sh` | A new employee from the script to a real first logon (password change, drives, printer, a page printed), then offboarded and refused; dry runs change nothing; privileged role, double offboarding and Tier 0 refused | 32/32 | [joiner-leaver-test-report](docs/identity/joiner-leaver-test-report.md) |
| `scripts/linux-join-test.sh` | Real SSH logons with the AD password: logon and sudo by group, Kerberos SSO to SSH and SMB | 18/18 | [join-test-report](docs/linux/join-test-report.md) |
| `scripts/drill.sh dc-failure` | hq-dc01 (PDC, all FSMO roles) goes down: what keeps working, detection, recovery | see report | [drill](docs/runbooks/drills/dc-failure.md) |
| `scripts/drill.sh vpn-down` | The site-to-site tunnel drops: each site keeps working on its own, then converges | see report | [drill](docs/runbooks/drills/vpn-down.md) |
| `scripts/drill.sh wan-failover` | HQ's main line is cut: detection, users' Internet and the tunnel on the backup line (outage measured from a user's VLAN), then failback | see report | [drill](docs/runbooks/drills/wan-failover.md) |
| `scripts/drill.sh printer-offline` | A printer goes dark: jobs wait, the other printer keeps printing, a stale job is cancelled, a spooler restart clears it, and every job still queued prints by itself (a restart can lose a waiting job: measured 1 in 6) | 11/11 | [drill](docs/runbooks/drills/printer-offline.md) |

`scripts/test-all.sh` runs every suite and drill above except the `ad.yml` gates (they run with
the playbook), in dependency order, and regenerates the reports. It is the release check: its log,
the reports and the host memory report ([capacity](docs/capacity/test-all.md)) are attached to
each release.

On every push, CI runs:

- pre-commit: gitleaks, terraform fmt/validate, yamllint, markdownlint, shellcheck, ansible-lint
  (production profile), and an answer-file limit check;
- `terraform test` of the module;
- `packer validate` of every template.

Every playbook reports `changed=0` on a second run.

## Operations

- Runbooks: [DC failure](docs/runbooks/dc-failure.md), [VPN down](docs/runbooks/vpn-down.md),
  [ISP outage](docs/runbooks/isp-outage.md), [DHCP exhaustion](docs/runbooks/dhcp-exhaustion.md),
  [printing](docs/runbooks/printing.md). All
  but DHCP exhaustion are rehearsed by drills.
- Incident write-ups (5 whys):
  - [Windows clones hang at first boot](docs/rca/2026-11-28-ws2022-clone-hang.md): five root causes.
  - [The forest clock ran 42 min behind](docs/rca/2026-11-30-forest-clock-drift.md): the host
    suspended and every VM clock froze; found by the companion repo's hardened backup repository.
- Each role's README lists the pitfalls found while building it, with the observed evidence.

## Rebuild from scratch

Prerequisites:

- Proxmox VE 9 with an API token `terraform@pve!tf` in `~/.config/pve/terraform-token.json`;
- the installation ISOs on `local` (see `packer/*/variables.pkr.hcl`);
- `packer`, `terraform`, `ansible-core` (with pywinrm), `wg` and `jq` on the host.

Secrets are generated on first use into `~/.config/lab/` (chmod 600). They are never in the repo.

```sh
# 1. Images
scripts/packer.sh ws2022-core build; scripts/packer.sh ws2022-desktop build
scripts/packer.sh win11 build;       scripts/packer.sh opnsense build
scripts/tf.sh apply -target=proxmox_virtual_environment_vm.ubuntu_base   # cloud image 9100
scripts/packer.sh ubuntu build
scripts/smoke-test.sh 9001; scripts/smoke-test.sh 9002; scripts/smoke-test.sh 9003 win11; scripts/smoke-test.sh 9004 linux

# 2. VMs, and from the host (root, once): routes into the sites, and Internet for ISP B (#42).
#    The Terraform role needs SDN.Allocate for ISP B: pveum role modify TerraformProv --append 1 --privs SDN.Allocate
scripts/tf.sh apply
sudo install -m 0755 scripts/host/lab-routes /etc/network/if-up.d/ && sudo IFACE=vmbr1 /etc/network/if-up.d/lab-routes
sudo install -m 0755 scripts/host/lab-isp-b-nat /etc/network/if-up.d/ && sudo IFACE=ispb /etc/network/if-up.d/lab-isp-b-nat

# 3. Configuration, in dependency order (Terraform creates the printer containers stopped:
#    the companion repo's RAM profile starts them)
../hyperv-ha-dr-lab/scripts/lab-profile.sh ad-lab
for p in firewalls ad dhcp file-server clients linux print; do scripts/ansible.sh "playbooks/$p.yml"; done

# 4. Proof
scripts/fw-policy-test.sh; scripts/dhcp-failover-test.sh; scripts/fs-access-test.sh
scripts/gpo-logon-test.sh; scripts/linux-join-test.sh
```

## Repository layout

```text
packer/        golden templates (Windows: unattend + cloudbase-init; OPNsense; Ubuntu)
terraform/     module pve-vm (+ tests) and environments: lab, and ephemeral test envs
ansible/       inventory, roles, playbooks
tests/         test and drill runners (Python) with their YAML expectations
scripts/       entry points: packer.sh, tf.sh, ansible.sh, tests, drills, diagnostics
docs/          architecture, ADRs, RCA, runbooks, generated reports
```

## License

[MIT](LICENSE)
