# ADR-0008: Printing without driver installs by users

- Status: Accepted
- Date: 2026-12-02
- Issue: #39

## Context

The company needs one printer per site. Users must get the right printers at logon with no admin
rights. The CIS baseline is already in force (#33). It sets four relevant things:

- the spooler is off on member servers (5.2.1, 5.2.2), and they refuse client connections (18.7.1);
- only administrators may install printer drivers (`RestrictDriverInstallationToAdministrators=1`,
  18.7.10, Microsoft's default since KB5005652);
- the client warns and asks for elevation on Point and Print driver installs (18.7.12/13);
- Windows protected print (WPP) is on, so only Microsoft's inbox class drivers run (18.7.9).

The usual way to give users printers is Group Policy Preferences "Shared Printer" items. Measured
on br-cl01 (Windows 11 26100.9974):

- the GPP printers extension calls `InstallDriversEx` for the server's driver, as the user, before
  connecting. It fails with `0x80070005 Access is denied` (GPP trace, event 4098), and the user
  gets no printer;
- installing the same driver on the client as admin beforehand does not help. The client's inbox
  copy (10.0.26100.9974) is not the server's (10.0.20348.1006), and each cumulative update moves
  it again;
- the standard connection API (`AddWindowsPrinterConnection`, also what *Add a printer* uses), run
  as the same user, connects at once. It installs nothing: the client renders with the inbox
  *Microsoft enhanced Point and Print driver*.

## Decision

1. **One print server, hq-fs01**, with Type 4 class-driver queues (Microsoft PCL6 Class Driver,
   inbox, isolated). Central ACLs (one DL group per printer, AGDLP), audit (event 307) and driver
   control.
2. **`RestrictDriverInstallationToAdministrators` stays 1**, and Point and Print is restricted to
   hq-fs01 (also for package Point and Print). We do not set it to 0, the usual workaround.
3. **A user logon script, not GPP items.** GPO `CORP-U-Printers` runs `Connect-Printers.ps1`, which
   is generated from the inventory. It uses the standard API, connects exactly the printers whose
   DL group is in the user's token, removes the ones that are not, and sets the site's default
   printer. The logon script delay is set to 0.
4. **The print server is a scoped CIS exception.** GPO `CORP-C-PrintServer` is filtered to
   `G-PrintServers` and linked first. The exception register scopes it to `hosts: [hq-fs01]`, so
   the scan still fails the spooler on any other member.
5. **A fixed RPC range on the print server** (`Rpc\Internet` 49100-49199), because the spooler's own
   port policy is ignored by Server 2022 (measured). The firewalls open 135 and that range to
   hq-fs01 only.
6. **Printers in their own VLAN** per site (35, 135). Only the print server may send them jobs,
   and they may reach nothing internal.

## Consequences

- Users never install drivers, and the PrintNightmare path stays closed with no exception on the
  clients.
- A printer that needs a vendor driver (a feature the class driver lacks) needs an admin to
  deploy the driver first (#40). That is deliberate.
- A logon script is code in SYSVOL. It is generated and idempotent, logs per user
  (`%LOCALAPPDATA%\Corp\printers.log`), and the logon test proves it for every test user. A GPO
  console shows a script, not a list of printers. The design doc maps one to the other.
- Group changes reach users at their next logon (a new token), the same as drive maps. This only
  holds with `SyncForegroundPolicy=1` on the workstations. With the default fast logon (cached
  credentials), it takes two logons, and the first logon test failed for that reason.
- Single print server: no printing while hq-fs01 is down (a documented limit, see
  [docs/print/README.md](../print/README.md#limits)).
- Branch jobs cross the tunnel twice. That is acceptable at this size.

## Alternatives considered

- **GPP Shared Printer items**: they fail (above), unless driver installation is opened to users.
- **`RestrictDriverInstallationToAdministrators=0` with Point and Print restricted to hq-fs01**:
  works, and is common. It is rejected because a compromise of the print server, or of its DNS
  name, would push code to every client as SYSTEM. The design needs no installs anyway.
- **Deployed Printers (Print Management → Deploy with Group Policy)**: no default printer, and
  per-group targeting needs one GPO per printer group.
- **Direct IP printing from clients**: no central ACL, no audit, and a driver on every client. The
  firewall denies it.
- **Universal Print / IPP everywhere**: the direction WPP points to. It needs a cloud tenant or
  IPP-capable printers. Revisit when the lab has a tenant.
