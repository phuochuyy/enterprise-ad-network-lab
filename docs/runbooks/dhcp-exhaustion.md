# Runbook: DHCP scope exhaustion

| | |
| --- | --- |
| Service | DHCP for the Users VLANs: `HQ-Users` 172.16.30.0/24 and `Branch-Users` 172.17.30.0/24 |
| Servers | hq-dc01 and br-dc01, failover `HQ-BRANCH-DHCP` (load balance 50/50, MCLT 5 min in the lab) |
| Pool | .100 to .199 per scope (100 addresses), lease 8 h, defined in `ansible/inventory/group_vars/domain_controllers.yml` (`dhcp_scopes`) |
| Severity | High: new or rebooted clients get no address; existing leases keep working until they expire |
| Drill | Tabletop. Every command below was run on the live lab while writing this runbook. A real exhaustion needs 100+ clients, which the lab does not have |

## Symptoms

- Clients come up with **169.254.x.x** (APIPA) or with no IPv4. `ipconfig /all` shows
  "Autoconfiguration IPv4 Address".
- DHCP log `Microsoft-Windows-Dhcp-Server/Operational` and the System log on either DC:
  - **1063**: no addresses available to lease in the scope;
  - **1020**: the scope is almost full.
- Users in one VLAN only. The other site is usually fine.

## Impact

- New clients, rebooted clients and clients whose lease has expired get no address. A client
  with a valid lease keeps it and keeps working.
- One scope does not affect the other. The failover partner draws on the **same** pool, so it
  does not help either.

## Triage (10 min)

Run on either DC, over WinRM or on the console.

1. **How full is each scope?**

   ```powershell
   Get-DhcpServerv4ScopeStatistics | Format-Table ScopeId, Free, InUse, PercentageInUse, Reserved
   ```

   The scope is exhausted when `Free` = 0 on **both** DCs (each server holds half the pool in
   load-balance mode).

2. **Who holds the leases?** A growing number of unknown MACs or hostnames points to a rogue
   device, a VM template cloned without a new MAC, or a lease flood.

   ```powershell
   Get-DhcpServerv4Lease -ScopeId 172.16.30.0 |
       Sort-Object LeaseExpiryTime | Format-Table IPAddress, ClientId, HostName, AddressState, LeaseExpiryTime
   Get-DhcpServerv4Lease -ScopeId 172.16.30.0 | Group-Object HostName | Sort-Object Count -Descending | Select-Object -First 10
   ```

3. **Declined addresses.** An address that is already in use (for example a static IP inside the
   pool) is declined by the client and marked `BAD_ADDRESS`. It is unusable until it expires.

   ```powershell
   (Get-DhcpServerv4Lease -ScopeId 172.16.30.0 -BadLeases).Count
   ```

4. **Is failover healthy?** In `CommunicationInterrupted` each server only hands out its own
   share of the free addresses, so the scope can run dry early. In that case use
   [vpn-down.md](vpn-down.md) or [dc-failure.md](dc-failure.md).

   ```powershell
   Get-DhcpServerv4Failover | Format-Table Name, State, PartnerServer, MaxClientLeadTime
   ```

5. **Find a rogue VM by its MAC on the Proxmox host:**
   `grep -ril '<mac>' /etc/pve/qemu-server/`. The MAC is in the lease's `ClientId`, with `-`
   instead of `:`.

## Recovery

Apply the change **as code**, so that the next converge does not undo it, and let the role
replicate it to the partner (`Invoke-DhcpServerv4FailoverReplication`).

| Cause | Fix |
| --- | --- |
| Rogue or cloned device | Remove or shut down the VM or device. Then delete its leases: `Remove-DhcpServerv4Lease -ScopeId <scope> -ClientId <mac>`, on the primary hq-dc01 |
| Many `BAD_ADDRESS` leases | Find the static address inside the pool and move it out. Then run `Remove-DhcpServerv4Lease -ScopeId <scope> -BadLeases` |
| Genuine growth | Widen `start`/`end` (or the subnet) of the scope in `dhcp_scopes`, then run `scripts/ansible.sh playbooks/dhcp.yml` |
| Short-lived clients (guests, labs) | Shorten `lease` in `dhcp_scopes` (for example `02:00:00`) and run the playbook. Expired leases free up faster |
| Failover not Normal | Restore the partner or the tunnel first. As a last resort, when the partner is down for good, run `Set-DhcpServerv4Failover -Name HQ-BRANCH-DHCP -PartnerDown` on the survivor: it takes over the whole pool after MCLT |

**Emergency only (outside code):** `Add-DhcpServerv4ExclusionRange` or a temporary wider range
on hq-dc01, then `Invoke-DhcpServerv4FailoverReplication -Name HQ-BRANCH-DHCP -Force`. Back-port
the change to `dhcp_scopes` the same day. The next `dhcp.yml` run enforces the code.

## Verification

- `Get-DhcpServerv4ScopeStatistics`: `PercentageInUse` below 80 % on both DCs.
- An affected client gets an address: `ipconfig /renew` on Windows, `networkctl renew` on Linux.
- No new 1063 event for 15 min.
- `scripts/ansible.sh playbooks/dhcp.yml` reports `changed=0` once the fix is in code.

## Prevention

- Alert on `PercentageInUse` ≥ 80 % (the monitoring stack is a later project). Until then, check
  `Get-DhcpServerv4ScopeStatistics` in the daily checks.
- Keep static addresses out of the pools (below .100 in the Users VLANs). Reservations sit in the
  pool by design.
