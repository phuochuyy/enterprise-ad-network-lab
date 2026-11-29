# Runbook: domain controller failure

| | |
| --- | --- |
| Service | AD DS, DNS, Kerberos/LDAP, DHCP (failover), SYSVOL (DFSR) on **hq-dc01** (HQ) and **br-dc01** (Branch) |
| Roles | hq-dc01 holds **all five FSMO roles** and is the **PDC emulator**: the domain's time source (from hq-fw01) and where lockouts and password changes land first |
| Severity | Medium while the other DC is up: everything fails over. High when the lost DC must be rebuilt, or when the failure lasts longer than the FSMO-dependent work can wait |
| Drill | `scripts/drill.sh dc-failure` → [drills/dc-failure.md](drills/dc-failure.md). hq-dc01, the worst case, is taken down on the live lab |

## Symptoms

- `Test-NetConnection <dc> -Port 389` fails, or the VM is not running: `pve` web UI, or
  `qm status 201` on the host.
- On the surviving DC:
  - `repadmin /showrepl` shows the links from the lost DC failing with **1722** (RPC server
    unavailable);
  - `Get-DhcpServerv4Failover` shows **CommunicationInterrupted**.
- Clients notice little. Logons, DNS and Kerberos fail over to the other DC, because every client
  and server has both DCs as resolvers: from DHCP option 6, or set statically. The first query
  can be slow while the resolver times out on the dead DC.
- Linux (sssd): `sudo sssctl domain-status corp.huylab.internal --online` stays `Online`, and a
  logon still yields a TGT (`klist`). `--active-server` can keep naming the dead DC until sssd
  reconnects, while Kerberos has already found the other DC through DNS SRV (observed in the
  drill). Do not read it as "sssd did not fail over".

## Impact (measured in the drill, hq-dc01 down)

| Keeps working (through br-dc01 over the tunnel) | Degraded or stops |
| --- | --- |
| Logons with a Kerberos TGT, at both sites | Schema, domain-naming and RID master operations. New objects work while the RID pool lasts |
| DNS for the whole domain (AD-integrated zones on both DCs) | Password changes and lockouts are no longer funnelled to the PDC; they replicate normally |
| Kerberos service tickets: SMB to hq-fs01, SSH with GSSAPI | Domain time hierarchy: br-dc01 keeps time but has no reliable source |
| DHCP for both scopes, from br-dc01 | GPO edits (they target the PDC by default) |

## Triage (10 min)

1. **Is the DC down or unreachable?** Check the VM state on Proxmox. If the VM runs but the DC is
   unreachable, check the network and firewall path:
   [vpn-down.md](vpn-down.md) when only the other site is unreachable.
2. **Will it come back?** A rebooting or hung VM is recovered with path A. A corrupted OS or a
   lost disk is recovered with path B.
3. **What does the survivor see?**

   ```powershell
   repadmin /replsummary
   Get-DhcpServerv4Failover | Format-Table Name, State
   netdom query fsmo
   ```

## Recovery

### A. The DC comes back (hours at most)

1. Start it with `qm start 201`, or with `Start` in the UI. Wait for WinRM 5986 or the console.
2. **SYSVOL**: DFSR must report state 4 (Normal):

   ```powershell
   (Get-CimInstance -Namespace root/microsoftdfs -ClassName dfsrreplicatedfolderinfo |
       Where-Object ReplicatedFolderName -eq 'SYSVOL Share').State
   ```

   After a **dirty** shutdown (power loss, hard stop), Windows Server 2012+ pauses DFSR
   replication (event **2213**). Resume it with the command in the event text:
   `wmic /namespace:\\root\microsoftdfs path dfrsVolumeConfig where volumeGuid="<guid>" call ResumeReplication`.
3. **AD replication**: on each DC's console, run `repadmin /syncall /AdeP`. Over WinRM, pull per
   partition instead: `foreach ($nc in (Get-ADRootDSE).namingContexts) { repadmin /replicate localhost <other-dc>.corp.huylab.internal $nc }`.
   See [vpn-down.md](vpn-down.md) for why `/syncall` fails over WinRM.
4. **DHCP** returns to Normal on its own once both partners talk again.
5. Converge from code: run `scripts/ansible.sh playbooks/ad.yml`. Its health gates (dcdiag,
   SYSVOL, repadmin) must pass, and the run must report `changed=0`.

### B. The DC is lost for good

1. **Seize the FSMO roles** on the survivor, if the lost DC held them (hq-dc01 does):

   ```powershell
   Move-ADDirectoryServerOperationMasterRole -Identity br-dc01 -OperationMasterRole 0,1,2,3,4 -Force
   ```

   The lost DC must **never** come back online with its old disk afterwards: delete the VM.
2. **Time source**: the new PDC needs an external source. In code, set `ad_forest_root_dc:
   br-dc01` and `ad_pdc_ntp_peer: 172.17.20.1` (br-fw01) in `group_vars/domain_controllers.yml`.
   Then run `ad.yml`. It applies `w32tm /config /manualpeerlist:<peer> /syncfromflags:manual /reliable:yes`.
3. **Metadata cleanup** of the lost DC, on the survivor:

   ```powershell
   ntdsutil "metadata cleanup" "remove selected server CN=HQ-DC01,CN=Servers,CN=HQ,CN=Sites,CN=Configuration,DC=corp,DC=huylab,DC=internal" q q
   ```

   Then delete its stale DNS records (A, `_msdcs` CNAME, SRV) if they remain.
4. **DHCP**: put the survivor in partner-down, so it can use the whole pool after MCLT (5 min in
   the lab): `Set-DhcpServerv4Failover -Name HQ-BRANCH-DHCP -PartnerDown`.
5. **Rebuild from code**:
   - `scripts/tf.sh apply` recreates VM 201 from `tpl-ws2022-core`;
   - `scripts/ansible.sh playbooks/ad.yml` promotes it back into its site;
   - `playbooks/dhcp.yml` re-creates the failover relationship.

   Decide whether to move the FSMO roles back (`Move-ADDirectoryServerOperationMasterRole`
   without `-Force`) and revert step 2.

## Verification

- `repadmin /replsummary`: 0 failures. `dcdiag /q`: no errors (the `ad.yml` gates check this).
- SYSVOL state 4 on every DC. `Get-DhcpServerv4Failover` shows Normal on both.
- `w32tm /query /source` on the PDC names the firewall. The other DC names the PDC.
- A real logon: `scripts/linux-join-test.sh` (SSH and Kerberos via hq-lnx01), and
  `scripts/gpo-logon-test.sh` (Windows logons and GPO on br-cl01).

Path B is **not drilled** on the lab. It follows Microsoft's documented procedure, and its
rebuild steps are the same code that built the lab.
