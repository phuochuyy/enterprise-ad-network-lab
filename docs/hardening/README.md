# AD hardening and compliance

The forest is hardened as code and every control is proven against the live lab. A CIS-aligned
scan measures each Windows host, and every deviation that stays is a justified exception in a
register. Issue #33, ADR-0007.

```bash
scripts/ansible.sh playbooks/hardening.yml    # apply: AD controls + CIS baseline GPOs (idempotent)
scripts/hardening-test.sh                     # prove each control -> docs/hardening/test-report.md
scripts/ansible.sh playbooks/compliance.yml   # CIS scan + exceptions -> docs/hardening/compliance-report.md
```

Needs the `ad-lab` profile (both DCs, hq-fs01, br-cl01).

## Controls

| Control | How | Proof (test-report.md) |
| --- | --- | --- |
| AD Recycle Bin | Enabled forest-wide (irreversible by design) | A user with a group membership is deleted and restored: same SID, OU, attributes, membership |
| Tier 0 admins | `t0.*` in OU=Admin; rights only through `G-Tier0-Admins` (Domain Admins) | Effective membership read back |
| Protected Users | `G-Tier0-Admins` nested in it | NTLM logon as `t0.admin01` refused, Kerberos logon on a DC works |
| Tier 0 password policy | `PSO-Tier0-Admins`: 16 characters, history 24, lockout 5 / 30 min | Resultant policy; a 15-character password is refused; a normal user keeps the domain policy |
| Tier 0 logon restrictions | `CORP-C-Tier0-LogonRestrictions` on the Servers and Workstations OUs: deny interactive, RDP, network, batch, service | On hq-fs01 and br-cl01, each logon type fails with error 1385; a normal user still logs on (control); event 4625 with status `0xC000015B` is logged |
| Windows LAPS, members | `CORP-C-LAPS`: local `Administrator`, 20 characters, 30 days, encrypted, reset 8 h after use | Password in AD and encrypted; rotation gives a new password; the new one logs on and the old one is refused; `u.it01` (DL-LAPS-Read) reads it, `u.finance01` does not |
| Windows LAPS, DCs | `CORP-C-LAPS-DSRM`: DSRM password, decryptable by Domain Admins only | Managed and encrypted on both DCs; the Tier 1 reader cannot read it |
| Advanced audit policy | `CORP-C-AuditPolicy`: 30 subcategories (Microsoft baseline), subcategory settings forced, 192 MB Security log | `auditpol` on every host matches; user creation and deletion (4720, 4726) are in the DC's log |
| DC network profile | `AlwaysExpectDomainController` (CIS DC GPO) | Every host is on DomainAuthenticated, so the Domain firewall profile is in force |
| CIS baseline | `CORP-C-CIS-DomainControllers`, `-MemberServers`, `-Workstations`, generated from the CIS finding list minus the exceptions | compliance-report.md |

`hardening.yml` is idempotent: a second run reports `changed=0`.

## Design decisions

- **Named Tier 0 admins, and `Administrator` as the exception** (ADR-0007).
  - Ansible and the tests reach the hosts with NTLM from a host that is not domain-joined.
  - Protected Users forbids NTLM, so the automation identity cannot be a protected Tier 0
    account yet.
  - `CORP\Administrator` is break-glass and automation. It is the single exception, until AD CS
    (#35) brings certificate-based WinRM and Kerberos.
- **Automation connects to members as `CORP\Administrator`.** LAPS now owns the local
  `Administrator` password. `domain_member` probes the domain identity and uses the template's
  local account only while a host is not joined yet; both paths are tested.
- **LAPS on the DCs manages the DSRM password, for Tier 0 only.** The DC restore drill of
  `hyperv-ha-dr-lab` does not need it: it works through the guest agent as SYSTEM. Tier 1 LAPS
  readers have no right on the Domain Controllers OU.
- **One source for scan and fix.** The CIS baseline GPOs are generated from the same pinned
  HardeningKitty finding list the scan uses (`scripts/hardening/cis_baseline.py`, unit-tested in
  CI), minus the register `cis-exceptions.yml`.
  - An ID in the register is never written to a GPO, and is removed from it if it was there.
  - Settings owned by a purpose-built GPO (LAPS, audit) stay there, so two GPOs never fight
    over a value.
- **Only registry-based CIS findings are generated.** User rights, account policies and the
  audit policy come from the purpose-built controls above. Whatever is still open is the
  backlog in the report.

## Scanner

[HardeningKitty](https://github.com/scipag/HardeningKitty) by scip AG:

- Licence: MIT, checked on 2026-12-01.
- Pinned release: `v.0.9.4`, verified by SHA-256 before use (`roles/cis_scan/defaults`).
- Mode: **audit only**. It reads the effective settings (`secedit`, `auditpol`, registry) with
  built-in tools and changes nothing.

| OS | Finding list |
| --- | --- |
| Windows Server 2022 (DCs, hq-fs01) | CIS Microsoft Windows Server 2022 v4.0.0: Member Server profile, plus the DC-only items |
| Windows 11 24H2 (br-cl01) | CIS Microsoft Windows 11 Enterprise 24H2 |

## Operations

- **Read a LAPS password**: on br-cl01, use RSAT *Active Directory Users and Computers*,
  computer object, **LAPS** tab. Or in PowerShell, as a member of `DL-LAPS-Read`:
  `Get-LapsADPassword hq-fs01 -AsPlainText`. The password is reset 8 hours after use.
- **Rotate now**: `Reset-LapsPassword` on the host. From AD, use
  `Set-LapsADPasswordExpirationTime`.
- **Restore a deleted object**:

  ```powershell
  Get-ADObject -IncludeDeletedObjects -Filter 'isDeleted -eq $true -and Name -like "*name*"' |
      Restore-ADObject
  ```

- **Add a Tier 0 admin**: add the account to `ad_tier0.admins` in
  `group_vars/domain_controllers.yml` and run `hardening.yml`. Never add accounts directly to
  Domain Admins.
- **Accept a deviation**: add the ID, its scope and the reason to `cis-exceptions.yml`, then
  run `hardening.yml` (the GPO drops the value) and `compliance.yml`.

## Known issues

- Windows 11 24H2 logs LAPS event **10108**: the schema lacks `msLAPS-CurrentPasswordVersion`.
  This attribute detects a host rolled back to an older image. The `Update-LapsADSchema` of
  Server 2022 at 20348.2113 predates it, and that build is the newest Windows Update offers
  these servers (#47). Every primary LAPS scenario works without it; the newer schema comes
  with a newer server build.
