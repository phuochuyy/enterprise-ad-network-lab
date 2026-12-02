# Runbook: printing - printer offline, queue stuck, user has no printer

| | |
| --- | --- |
| Service | Print server hq-fs01 (spooler, queues HQ-PRN01 and BR-PRN01, raw TCP 9100 to the printers). Users connect at logon through `CORP-U-Printers` ([design](../print/README.md)) |
| Severity | Medium: one printer down affects one site's printing. hq-fs01 down affects all printing (no second print server) |
| Drill | `scripts/drill.sh printer-offline` → [drills/printer-offline.md](drills/printer-offline.md) (real outage on the live lab) |

Remote commands run from an admin PowerShell with RSAT, or on hq-fs01 (Server Core) through
`Enter-PSSession hq-fs01`.

## Symptoms

| What the user says | Most likely | Go to |
| --- | --- | --- |
| "It says *Error* / my document sits in the queue" (one printer, several users) | Printer offline: no power, network, or paper | [A](#a-printer-offline) |
| "Nothing prints, other documents are stuck behind mine" | A stuck job blocks the queue | [B](#b-queue-stuck) |
| "Nobody can print anywhere" | Spooler on hq-fs01 hung, or hq-fs01 down | [C](#c-spooler-hung-or-server-down) |
| "I don't have the printer" / "the default printer is wrong" (one user) | Groups, or the logon script | [D](#d-a-user-has-no-printer) |

## Triage (5 min)

1. **Queues and jobs** on the print server:

   ```powershell
   Get-Printer -ComputerName hq-fs01 | Select-Object Name, PrinterStatus, JobCount
   Get-PrintJob -ComputerName hq-fs01 -PrinterName BR-PRN01 | Select-Object Id, UserName, DocumentName, JobStatus, SubmittedTime
   ```

2. **Can the server reach the printer?** The ports have no SNMP, so `PrinterStatus` keeps saying
   **Normal** while the printer is dead (measured in the drill). The jobs show
   `Printing, Retained`. A failed connection is the real sign:

   ```powershell
   Invoke-Command hq-fs01 { Test-NetConnection 172.17.35.50 -Port 9100 }   # BR-PRN01; HQ-PRN01 is .16.35.50
   ```

3. **Is the spooler alive?** `Get-Service -ComputerName hq-fs01 Spooler`. Also check the event log
   `Microsoft-Windows-PrintService/Admin` on hq-fs01.

## A. Printer offline

Detection (measured in the drill): `Test-NetConnection ... -Port 9100` fails, the first job
shows `Printing, Retained` and the rest wait behind it, and `Get-Printer` still says `Normal`.
Nothing is lost, and **the other printer keeps printing** (a test page reached HQ-PRN01 in 6 s
during the outage): one dead printer does not block the server.

1. Get the printer back: power, cable, paper. In the lab, on the admin host:
   `ssh -i ~/.config/lab/id_ed25519 root@172.17.35.50 systemctl start print-device`.
   (A real printer: check its panel. Branch printers also need the tunnel, so check
   [vpn-down](vpn-down.md) if *both* Branch servers and the printer are unreachable.)
2. **Do nothing to the queue.** The spooler retries by itself, and waiting jobs print when the
   printer answers again (drill: the waiting job arrived 6 s after the printer was back).
3. Ask the users whether the waiting documents are still wanted. Cancel the ones that are not
   (B.1) before the printer comes back, or they print 2 hours late.

## B. Queue stuck

1. Cancel the stuck job, and only that one:

   ```powershell
   Remove-PrintJob -ComputerName hq-fs01 -PrinterName BR-PRN01 -ID <Id>
   ```

   A job that waits in the queue disappears at once. The job the server is *sending* (status
   `Printing`) may only turn into `Deleting, Printing, Retained` and stay there while the port
   keeps retrying a dead printer (measured: one drill run deleted it at once, the next one left
   it in `Deleting`).
2. Still listed as `Deleting`, or the queue does not move: restart the spooler (C.1). A job marked
   `Deleting` is always gone after the restart. Queued jobs are spool files on disk and usually
   survive it: measured, 5 of 6 restarts kept every waiting job. The one that lost a job came right
   after a cancel stuck in `Deleting`, and it left an orphan spool file the spooler no longer
   listed. So **after every restart, run `Get-PrintJob` again** and tell the owners of the jobs that
   are gone to print again. Do not promise that nothing is lost.
3. Orphans: with **every queue empty** (`Get-Printer | Where-Object JobCount -gt 0` returns
   nothing), stop the spooler, delete the files in `C:\Windows\System32\spool\PRINTERS`, and start
   it again. A few 0-byte `PP*.TMP` files may stay locked by another process. They are harmless
   and go at the next reboot.
4. A job that never leaves *Printing* when the printer is reachable points to the driver.
   Driver isolation keeps a crashing driver in its own `PrintIsolationHost.exe`. Look for driver
   errors in `PrintService/Admin`.

## C. Spooler hung or server down

1. Spooler hung: `Invoke-Command hq-fs01 { Restart-Service Spooler }`. Afterwards check that it
   listens inside the RPC range the firewalls open:
   `Invoke-Command hq-fs01 { Get-NetTCPConnection -State Listen -OwningProcess (Get-Process spoolsv).Id }`.
   Expect 49100-49199. A port outside it means the RPC range was lost: run
   `scripts/ansible.sh playbooks/print.yml`, which reboots once to apply it.
2. hq-fs01 down: nobody prints, and there is no failover (a [known limit](../print/README.md#limits)).
   Users' jobs wait on their own machines. Start the VM, then check C.1.

## D. A user has no printer

1. The logon script's log, on the user's machine: `%LOCALAPPDATA%\Corp\printers.log`
   (`connected ...`, `default ...`, or `FAILED ... <reason>`).
2. No log at all: `gpresult /r /scope user` must list `CORP-U-Printers`.
3. Log says nothing was connected: check the user's groups. Their site group (`G-Staff-HQ` or
   `G-Staff-Branch`) or `G-Management` must be a member of `DL-PRN-<printer>-Print`. Group
   changes reach the user at their **next logon** (a new token). Ask them to sign out and in.
   If one sign-in is not enough, check that the logon was not made with cached credentials:
   Security event 4624 on the client must show **logon type 2**, not 11. Type 11 means the
   workstation is not getting `SyncForegroundPolicy=1` (`CORP-C-WorkstationBaseline`). Without
   it the token carries the groups of the *previous* logon. Measured: the first test run gave
   two HQ users no printer for exactly that reason.
4. `FAILED ... Access is denied`: the user is not in the printer's DL group. That is by design
   when they belong to the other site. Change the group (a request, #44), not the printer ACL.
5. `FAILED ... The specified server does not exist`: the client cannot reach the spooler's RPC.
   Run `Test-NetConnection hq-fs01 -Port 135` from the client, then C.1 for the port range.
   (This was the very first bug: 135 was closed from Branch Users.)

**Never** fix "cannot add a printer" by setting `RestrictDriverInstallationToAdministrators` to 0
([why](../print/README.md#point-and-print-hardening)).

## After the incident

- Jobs printed while the printer was down: count them in event 307 (`PrintService/Operational`
  on hq-fs01) for the time window.
- A printer that keeps going offline is a hardware ticket. A recurring stuck queue on one queue is
  a driver ticket.
