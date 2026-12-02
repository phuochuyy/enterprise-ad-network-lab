# Printing (issue #39)

One print server for the company, one printer per site. Users print only through the
server and only to the printers their groups allow. They get the right printers at logon without
admin rights, and no user ever installs a printer driver.

| Piece | Where | Built by |
| --- | --- | --- |
| Print server `hq-fs01` (Server Core 2022, with the file server) | HQ Servers VLAN, 172.16.20.21 | role `print_server` |
| `HQ-PRN01` (Production office) | HQ **Printers VLAN 35**, 172.16.35.50 | `terraform/envs/lab/printers.tf`, role `print_device` |
| `BR-PRN01` (Branch office) | Branch **Printers VLAN 135**, 172.17.35.50 | same |
| Groups and GPOs | AD | roles `ad_identities`, `print_policy` |

Apply: `scripts/ansible.sh playbooks/print.yml` (devices → groups → GPOs → server). A second
run changes nothing.

## The printers are emulated

The lab has no physical printer. Each printer is a 128 MB unprivileged LXC container that speaks
the raw JetDirect protocol (TCP 9100), like an office printer's network card. It keeps every job
it receives, with one JSON line per job in `/var/lib/print-device/jobs.log`: time, sender, bytes
and SHA-256. So a test can prove that a page sent by a user reached the right printer. It cannot
show that ink reached paper. Stopping its service (`systemctl stop print-device`) is "the
printer is offline".

What a real printer has and these do not: SNMP status (toner, paper jam). The server's ports are
created with SNMP off, so the queue only learns that a printer is down when a job fails to
connect. That is how the [runbook](../runbooks/printing.md) detects it.

## Who prints where (AGDLP)

| Printer | Domain local group (ACL: Print) | Members | Default printer for |
| --- | --- | --- | --- |
| HQ-PRN01 | `DL-PRN-HQ-PRN01-Print` | `G-Staff-HQ`, `G-Management` | `G-Staff-HQ` |
| BR-PRN01 | `DL-PRN-BR-PRN01-Print` | `G-Staff-Branch`, `G-Management` | `G-Staff-Branch` |

- Every user is in the site group of their `site` (role `ad_identities`, from `ad_users`). Moving a
  user between sites moves their printers too (#44).
- The queue's ACL gives Print to the DL group only. The default ACL's `Everyone: Print` and the
  ACE for the account that created the queue are removed. Administrators and CREATOR OWNER (manage
  your own documents) stay.
- The queues are published in AD (searchable as "Find printers"), with location and comment.

## How users get their printers: a logon script, not Group Policy Preferences

GPO `CORP-U-Printers` (linked to `OU=CORP`) runs `Connect-Printers.ps1` at logon, as the user. The
script is generated from the inventory's `printers` (role `print_policy`,
`files/Connect-Printers.ps1`). It:

1. compares the logon token's groups (SIDs, nested groups included) with each printer's DL group;
2. connects the printers the user may use and removes connections to company printers they may no
   longer use;
3. sets the default printer of the user's site, and turns off "Let Windows manage my default
   printer" so the default does not drift to the last printer used;
4. logs to `%LOCALAPPDATA%\Corp\printers.log` (the runbook's first check).

The token must be current. Windows 11 logs users on with **cached credentials** by default (fast
logon optimization). Measured: every test logon was type 11, and the token carried the groups of
the user's previous logon. So the HQ users, whose site groups were new, got no printer on their
first logon after the change. The same applies to revocation: a user removed from a group keeps
it for one more logon. `CORP-C-WorkstationBaseline` therefore sets *Always wait for the network
at computer startup and logon* (`SyncForegroundPolicy=1`). The logon test asserts type 2 for
every user.

`CORP-C-PrintClients` sets the logon script delay to 0, so the script runs at logon and not
5 minutes later (the Windows default).

**Why not GPP "Shared Printer" items, the usual tool.** They were the first design and they fail
here. The GPP printers extension installs the print server's driver package as the user before it
connects. With `RestrictDriverInstallationToAdministrators=1`, that is refused. Measured on
br-cl01 with GPP tracing: `InstallDriversEx: \\hq-fs01...\BR-PRN01 [hr = 0x80070005 "Access is
denied."]`, event 4098. Installing the same driver on the client as admin beforehand did not
help: the client's inbox copy is 10.0.26100.9974 and the server's 10.0.20348.1006, and the next
cumulative update would change it again. The standard connection API, run as the same user,
connects at once and installs nothing (see below). So the script uses that API.

## Point and Print hardening

PrintNightmare (CVE-2021-34527) and its follow-ups abused one thing: a non-admin user connecting
to a print server that hands them a driver, which then runs as SYSTEM on their machine. The
settings below close that path. Users still get their printers.

| Setting | Value | Set by |
| --- | --- | --- |
| Limits print driver installation to Administrators (`RestrictDriverInstallationToAdministrators`) | **1** | CIS GPO (18.7.10) |
| Point and Print Restrictions: users may only connect to these servers | `hq-fs01.corp.huylab.internal` only | `CORP-C-PrintClients` |
| ... when installing drivers / updating drivers | Show warning and elevation prompt | CIS GPO (18.7.12/13) |
| Package Point and Print: approved servers | `hq-fs01.corp.huylab.internal` only | `CORP-C-PrintClients` |
| Windows protected print (WPP) | Enabled: only Microsoft's inbox class drivers | CIS GPO (18.7.9) |
| Server driver | Microsoft PCL6 Class Driver (Type 4, inbox), **isolated** | role `print_server` |

**Why `RestrictDriverInstallationToAdministrators` stays 1.** This is Microsoft's default since
August 2021 (KB5005652). Setting it to 0 is the common workaround when users "cannot add
printers", and it reopens the attack: any server the user can reach could push a driver.
It is not needed here, because nothing needs to be installed:

- the printers use a Type 4 class driver, which never runs vendor code from the server;
- with WPP on, the client renders with the inbox *Microsoft enhanced Point and Print driver*
  (measured: the connection shows that driver, and no driver package was added to the client);
- connections are made with the standard API, as the user, and that API installs nothing.

A printer that needs a vendor driver is the case where an admin must act. The answer is to
install the driver as an admin (a software deployment, #40), not to set this to 0.

**Driver isolation.** The driver runs in its own `PrintIsolationHost.exe`. A crashing driver takes
down its own host, not the spooler and every queue with it.

## The print server is the one host that runs the spooler

The CIS member baseline turns the spooler off (5.2.1, 5.2.2) and refuses client connections (18.7.1) on
every member server. A print server needs both. GPO `CORP-C-PrintServer`:

- is filtered to the group `G-PrintServers` (only `hq-fs01$` is a member) and linked **first** on
  `OU=Servers,OU=HQ`, so it wins over the CIS GPO on that host and nowhere else;
- is a host-scoped exception in [cis-exceptions.yml](../hardening/cis-exceptions.yml)
  (`hosts: [hq-fs01]`). The compliance scan accepts it on hq-fs01 and still fails it on any other
  member.

Joining the group needs a fresh Kerberos ticket for the computer. The role purges it
(`klist -li 0x3e7 purge`) instead of rebooting. Measured: without that, gpresult shows the GPO as
"Denied (Security)".

### RPC ports

Clients reach the spooler with RPC over TCP: the endpoint mapper on 135, then the spooler's
dynamic port (measured: 49872). The firewalls cannot open "the spooler's port" when it moves
anywhere in 49152-65535. Two findings:

- The spooler's own *RPC over TCP port* policy (`RpcTcpPort`, CIS 18.7.7) is ignored by Server
  2022 build 20348.2113. Measured: set to 49100, then to 49200, and after a restart the spooler
  still took a dynamic port.
- What works: narrowing the host's whole dynamic RPC range (`HKLM\Software\Microsoft\Rpc\Internet`,
  `Ports = 49100-49199`), also in `CORP-C-PrintServer`. It is read at boot (the role reboots once),
  and the spooler then listens in the range (measured: 49105).

So the firewalls open exactly `135` and `49100-49199` from the Users VLANs to hq-fs01 (alias
`PORTS_PRINT_RPC`). Before this, the first logon test found no printers: 135 was not open from
Branch Users at all.

## Network

| From | To | Port | |
| --- | --- | --- | --- |
| HQ and Branch Users | hq-fs01 | 445, 135, 49100-49199 | Allow: SMB, then spooler RPC |
| hq-fs01 | HQ-PRN01, BR-PRN01 (over the tunnel) | 9100 | Allow: the only path a job takes |
| Users, other servers, DMZ | any printer | 9100 | **Deny**: nobody prints around the server (and its ACL and audit log) |
| Printers | anything internal | any | **Deny**: a printer is a device you do not trust |
| Printers | site firewall | DNS, NTP | Allow |
| Admin side (Mgmt VLAN, admin host) | printers | 22 | Allow: management |

Each case is in [tests/firewall/policy.yml](../../tests/firewall/policy.yml) and runs with real
traffic.

## Audit

`Microsoft-Windows-PrintService/Operational` is on (20 MB). Event **307** records each printed
document: user, client machine, printer, port, size and pages. The logon test reads it back for
the job each user prints.

## Evidence

| What | Where |
| --- | --- |
| Each test user, after a real interactive logon on br-cl01, gets exactly their printers and default printer. A test page printed **as the user** reaches the right device from the print server and appears in event 307 under the user's name. Connecting to the other site's printer is refused | [docs/gpo/logon-test-report.md](../gpo/logon-test-report.md) (`scripts/gpo-logon-test.sh`) |
| Printers reachable only from the print server and the admin side | `scripts/fw-policy-test.sh` (policy cases "Printers") |
| Printer offline, a stuck queue, a spooler restart: what users see, detection, recovery time | [docs/runbooks/drills/printer-offline.md](../runbooks/drills/printer-offline.md) (`scripts/drill.sh printer-offline`) |
| The spooler exception holds on hq-fs01 only | `playbooks/compliance.yml` report |
| GUI walkthrough | [docs/demo/printing.md](../demo/printing.md) |

## Limits

- **One print server, no failover.** If hq-fs01 is down, nobody prints; queued jobs wait on the
  clients. A second server with the same queues, or a print cluster, is the fix. It is not built,
  because the lab's RAM goes to the Hyper-V cluster (companion repo).
- **Branch jobs cross the tunnel twice** (client → HQ server → Branch printer). That is fine for an
  office of this size. A branch print server is the answer if the link becomes the bottleneck.
- No SNMP: the server only learns that a printer is down from a failed job.
