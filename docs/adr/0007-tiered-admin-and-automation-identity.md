# ADR-0007: Tiered administration, and the automation identity as its one exception

- Status: Accepted
- Date: 2026-12-01
- Issue: #33

## Context

Before #33, one identity did everything: the built-in `Administrator`. Ansible and every test
logged on with it over WinRM (HTTPS, NTLM), as the local account on member servers and clients
and as the domain account on the DCs. Measured on 2026-12-01:

- Domain Admins held only `Administrator`; OU=Admin was empty; no fine-grained password policy.
- The local `Administrator` of every member had the same password, from the template.
- Both DCs ran on the **Private** network profile, not DomainAuthenticated (Network Location
  Awareness starts before AD DS answers), so their Domain firewall profile was not in force.

Two constraints shape the fix:

1. Ansible and pywinrm reach the hosts from the Proxmox host, which is not domain-joined, so they
   authenticate with NTLM. Kerberos from there needs certificate-based WinRM or a keytab, which
   waits for the PKI of #35.
2. Protected Users turns NTLM off for its members. An automation account in Protected Users
   could not log on at all.

## Decision

1. **Tier 0 is the forest**: DCs, AD and the accounts that administer them. Named admins
   (`t0.*`) live in OU=Admin and get their rights from one group, `G-Tier0-Admins`, which is
   nested in Domain Admins and in Protected Users and is the subject of `PSO-Tier0-Admins`
   (16 characters, lockout after 5).
2. **Tier 0 never logs on to a lower tier.** On member servers and workstations,
   `G-Tier0-Admins` is denied every logon type: interactive, RDP, network, batch and service.
   A deny right wins over any allow, so a Tier 0 credential never reaches the memory of a
   member server or client.
   - The deny rights live in the CIS GPO of each tier (`CORP-C-CIS-MemberServers`,
     `-Workstations`), next to the CIS principals (Guests, local accounts).
   - A user right is never merged across GPOs: the GPO with the highest precedence that defines
     it wins whole. So each right has exactly one owner per tier.
   - The first version used a separate GPO, `CORP-C-Tier0-LogonRestrictions`. Retired: it would
     have fought the CIS GPOs over the same rights.
3. **Windows LAPS owns every local secret**, encrypted in AD:
   - members and clients: the local `Administrator`, readable and decryptable by `DL-LAPS-Read`
     (`G-IT-Admins` and Domain Admins);
   - DCs: the DSRM password, decryptable by Domain Admins only (Tier 0).
4. **Automation uses the domain `Administrator`, and that is the documented exception.**
   - It is the break-glass account and the automation identity.
   - It stays out of Protected Users (NTLM) and out of the Tier 0 deny group, so it may still
     log on to members over the network.
   - Its password is 24 random characters, kept only in the control node's user-only secrets
     file.
   - It reaches the hosts only through the admin path of the site firewalls.
   - Because LAPS rotates the local `Administrator`, Ansible and the tests now connect to
     members as `CORP\Administrator`. `domain_member` falls back to the local account only
     while a host is not joined yet.
5. **DCs expect the domain at boot** (`AlwaysExpectDomainController`, CIS DC GPO), so the Domain
   firewall profile is the one in force on them.

## Consequences

- Good: a stolen member or client yields neither a Tier 0 credential nor a password that
  works on another host. The DSRM password is no longer a static secret.
- Good: every control has a test against the live lab (`scripts/hardening-test.sh`).
- Accepted risk: the automation identity is a Domain Admin that authenticates with NTLM and may
  log on to members. It is the remaining lateral-movement path, so it is the one exception in
  the compliance report.
- Way out:
  1. AD CS (#35) issues WinRM certificates.
  2. Automation moves to Kerberos, or to certificate mapping, with a Tier 1 account for
     members and a Tier 0 account for the DCs.
  3. `Administrator` then joins Protected Users and the deny group, and stays break-glass only.
- Changing the automation identity touched `hyperv-ha-dr-lab` too: its Hyper-V nodes are
  members of `OU=Servers,OU=HQ`, so LAPS took over their local `Administrator` as well.
