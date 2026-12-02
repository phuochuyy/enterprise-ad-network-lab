# Role `gpo_baseline`

GPO baseline for the lab domain (issue #9), applied on the forest root DC by
`playbooks/clients.yml`. The data is in `group_vars/domain_controllers.yml`.

| Policy | Where | How it is written |
| --- | --- | --- |
| Password and lockout (12+ chars, complexity, history 24, 90 days, lockout 5 / 15 min) | domain | `Set-ADDefaultDomainPasswordPolicy` (the Default Domain Policy) |
| `CORP-U-DriveMaps`: P: Public for all; F: Finance, S: Sales, I: IT by group | linked to OU=CORP, user side | Group Policy Preferences `Drives.xml` with item-level targeting by group SID |
| `CORP-C-WorkstationBaseline`: deny all removable storage, no privacy screen or first-logon animation, always wait for the network at logon (current groups in the token, not cached ones) | Workstations OUs, computer side | `Set-GPRegistryValue` |

After any change, the role forces replication. It then waits until **every DC serves the same
GPO versions in AD and in SYSVOL**, so a client at either site gets the new policy as soon as
the playbook finishes.

Proof: `scripts/gpo-logon-test.sh` → `docs/gpo/logon-test-report.md`. It runs real interactive
logons on the Windows 11 client br-cl01, reads the drive maps back, checks the computer
baseline, and tests the lockout policy (5 bad passwords lock the account at the PDC).

## Pitfalls found while building it

1. **No cmdlet writes GPP drive maps.** The role writes `Drives.xml` into the GPO's SYSVOL
   folder, then sets the Drive Maps client-side extension (`{5794DAFD-…}` +
   `{2EA1A81B-…}`) in `gPCUserExtensionNames`. Finally it bumps the user version in the high
   16 bits of `versionNumber` and in `GPT.INI`, so clients notice. Each item's uid and timestamp
   are derived deterministically, so a run without changes rewrites nothing.
2. **Jinja and PowerShell braces.** PowerShell's `-f` format doubles braces (`{{…}}`), which
   Jinja reads as an expression. The script is wrapped in `{% raw %}`; values arrive through
   `parameters`.
3. **Server Core DCs have no GroupPolicy module.** It comes with the `GPMC` feature.
4. **Inter-site replication latency.** The first logon test ran right after the GPOs were
   created. br-cl01 asked br-dc01, which did not have them yet (site link: 15 min). Fix: the
   convergence gate above.
5. **Windows 11 keeps `DefaultPassword` after `AutoLogonCount` reaches 0.** The logon test
   deletes the autologon credentials itself after every logon, and also in a `finally` block.
6. **Lockout across sites (observed, not a bug).** Bad passwords at br-dc01 are chained to the
   PDC, which locks the account. br-dc01 itself learns of the lockout only with the next
   inter-site replication (urgent replication is intra-site), and until then it accepts the
   right password. The test pulls the account to the client's DC (`repadmin /replsingleobj
   localhost <PDC DSA GUID> <DN>` run on that DC, so its own DSA replicates; `Sync-ADObject`
   authenticates to the other DC as the WinRM user and fails on the double hop) and checks it
   shows LockedOut before it checks that the right password is refused.
7. **Bad passwords through an SMB server were not counted reliably (observed).** Sent from the
   client to hq-fs01, which passes the NTLM authentication on to a DC, one attempt in five
   sometimes did not raise `badPwdCount` at the PDC. The cause is unproven; the pass-through
   path is not under the test's control. The threshold is therefore proven deterministically at
   the PDC with `PrincipalContext.ValidateCredentials`: not locked after 4, locked at 5, right
   password refused. The client-side check remains for the cross-site part (pitfall 6).
