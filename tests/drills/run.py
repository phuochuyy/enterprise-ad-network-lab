#!/usr/bin/env python3
"""Runbook drills on the live lab: cause a real failure, prove what keeps working and what the
runbook's detection steps show, restore, and measure the recovery. Writes a Markdown report.

  dc-failure   hq-dc01 (PDC, all FSMO roles) goes down        runbook docs/runbooks/dc-failure.md
  vpn-down     the site-to-site tunnel drops (br-fw01 side)   runbook docs/runbooks/vpn-down.md
  printer-offline  br-prn01 stops answering; jobs pile up      runbook docs/runbooks/printing.md

The failure is always undone in a finally block, also when a check or the drill itself fails.
Usage: run.py <scenario> <report.md>      (scripts/drill.sh)
"""
import datetime
import json
import os
import subprocess
import sys
import time
from typing import Callable

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
import pve  # noqa: E402
from remote import Win, secrets, ssh_key, ssh_password, wait_port  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DOMAIN = "corp.huylab.internal"
DOMAIN_NC = "DC=corp,DC=huylab,DC=internal"
HQ_DC = {"name": "hq-dc01", "ip": "172.16.20.11", "vmid": 201}
BR_DC = {"name": "br-dc01", "ip": "172.17.20.11", "vmid": 202}
LNX = "172.16.20.61"  # hq-lnx01, the HQ member that the checks run from
BR_FW = "10.10.10.12"  # br-fw01 WAN
FILE_SERVER = "hq-fs01.corp.huylab.internal"
WG_CONTROL = "/usr/local/opnsense/scripts/wireguard/wg-service-control.php"
PRINT_SERVER = {"name": "hq-fs01", "ip": "172.16.20.21"}
PRINTERS = {"BR-PRN01": "172.17.35.50", "HQ-PRN01": "172.16.35.50"}  # queue -> emulated device
JOBS_LOG = "/var/lib/print-device/jobs.log"

# A domain user's real logon on hq-lnx01, then Kerberos onward to the file server.
LOGON_SCRIPT = r"""
read -r PW
echo "user=$(id -un)"
echo "tgt=$(klist 2>/dev/null | awk '/krbtgt\//{print $NF; exit}')"
echo "smb=$(smbclient //%s/IT --use-kerberos=required -c ls 2>&1 | grep -oE 'NT_STATUS_[A-Z_]+|blocks of size' | head -1)"
""" % FILE_SERVER


class Drill:
    def __init__(self, scenario: str):
        self.scenario, self.t0 = scenario, time.time()
        self.rows, self.events, self.failures = [], [], 0
        self.hq, self.br = Win(HQ_DC["name"], HQ_DC["ip"]), Win(BR_DC["name"], BR_DC["ip"])
        self.pw = secrets()["ad_test_user_password"]

    def elapsed(self) -> str:
        s = int(time.time() - self.t0)
        return f"{s // 60:02d}:{s % 60:02d}"

    def event(self, text: str) -> None:
        self.events.append((self.elapsed(), text))
        print(f"--- [{self.elapsed()}] {text}", flush=True)

    def record(self, ok: bool, phase: str, check: str, observed: str) -> None:
        self.failures += not ok
        self.rows.append((ok, phase, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {phase}: {check} - {observed}", flush=True)

    # --- probes ---------------------------------------------------------------------------
    def repl_failing(self, dc: Win) -> int:
        return int(dc.ps("@(repadmin /showrepl localhost /csv | ConvertFrom-Csv | "
                         "Where-Object { [int]$_.'Number of Failures' -gt 0 }).Count"))

    def sync(self, dc: Win) -> None:
        # Pull every partition from the other DC. Not "repadmin /syncall": over WinRM (NTLM, a
        # network logon without credentials) it binds to the DCs by their GUID names and gets
        # "Access is denied" (a double hop, even for itself). "/replicate localhost" only asks this
        # DC's own DSA, which pulls with the machine account.
        source = BR_DC["name"] if dc.name == HQ_DC["name"] else HQ_DC["name"]
        dc.ps(f"foreach ($nc in (Get-ADRootDSE).namingContexts) {{ repadmin /replicate localhost {source}.{DOMAIN} $nc | Out-Null }}; "
              "exit 0")

    def replicate_from(self, dc: Win, source: str) -> str:
        return dc.ps(f"(repadmin /replicate localhost {source}.{DOMAIN} {DOMAIN_NC} 2>&1 | Out-String).Trim()")

    def dhcp_state(self, dc: Win) -> str:
        return dc.ps("(Get-DhcpServerv4Failover).State")

    def sysvol_state(self, dc: Win) -> str:
        return dc.ps("(Get-CimInstance -Namespace root/microsoftdfs -ClassName dfsrreplicatedfolderinfo | "
                     "Where-Object ReplicatedFolderName -eq 'SYSVOL Share').State")

    def lnx_tcp(self, ip: str, port: int) -> bool:
        _, out = ssh_key(LNX, f"timeout 5 bash -c '</dev/tcp/{ip}/{port}' 2>/dev/null && echo open || echo closed")
        return out.endswith("open")

    def lnx_logon(self, user: str) -> dict:
        rc, out = ssh_password(LNX, user, self.pw, LOGON_SCRIPT)
        f = dict(line.split("=", 1) for line in out.splitlines() if "=" in line) if rc == 0 else {}
        f["rc"] = rc
        return f

    def sssd_online(self) -> str:
        _, out = ssh_key(LNX, f"sudo sssctl domain-status {DOMAIN} --online")
        return out.rsplit(":", 1)[-1].strip()

    def until(self, probe: Callable[[], object], ok: Callable[[object], bool], timeout: float, every: float = 15):
        start, value = time.time(), None
        while time.time() - start < timeout:
            try:
                value = probe()
            except Exception as exc:  # noqa: BLE001 - a DC that is still booting answers with errors
                value = f"error: {str(exc)[:80]}"
            if ok(value):
                return value, time.time() - start
            time.sleep(every)
        return value, None

    # --- shared phases --------------------------------------------------------------------
    def baseline(self) -> None:
        self.event("baseline: the lab is healthy before the failure")
        for dc in (self.hq, self.br):
            self.sync(dc)
            n = self.repl_failing(dc)
            self.record(n == 0, "baseline", f"{dc.name}: no failing replication links", f"{n} failing")
            s = self.dhcp_state(dc)
            self.record(s == "Normal", "baseline", f"{dc.name}: DHCP failover Normal", s)

    def logon_ok(self, phase: str, user: str, why: str) -> None:
        f = self.lnx_logon(user)
        ok = f.get("user") == user and f.get("tgt", "").lower() == f"krbtgt/{DOMAIN}@{DOMAIN}".lower()
        self.record(ok, phase, f"{user} logs on to hq-lnx01 with a Kerberos TGT ({why})",
                    f"TGT {f.get('tgt') or 'none'}" if f["rc"] == 0 else f"ssh rc={f['rc']}")
        self.record(f.get("smb") == "blocks of size", phase, f"{user} opens \\\\hq-fs01\\IT with the ticket",
                    "listed" if f.get("smb") == "blocks of size" else (f.get("smb") or "no answer"))

    def recovered(self) -> None:
        for dc in (self.hq, self.br):
            n, secs = self.until(lambda dc=dc: (self.sync(dc), self.repl_failing(dc))[1], lambda v: v == 0, 900, 30)
            self.record(secs is not None, "recovery", f"{dc.name}: replication converged, no failing links",
                        f"after {secs:.0f} s" if secs is not None else f"{n} failing after 15 min")
        for dc in (self.hq, self.br):
            s, secs = self.until(lambda dc=dc: self.dhcp_state(dc), lambda v: v == "Normal", 900, 20)
            self.record(secs is not None, "recovery", f"{dc.name}: DHCP failover back to Normal",
                        f"after {secs:.0f} s" if secs is not None else f"still {s}")


def dc_failure(d: Drill) -> None:
    d.baseline()
    d.event("FAILURE: hq-dc01 goes down (PDC, all FSMO roles, HQ's DNS and KDC)")
    try:
        pve.shutdown(HQ_DC["vmid"])
        d.event(f"hq-dc01 is {pve.status(HQ_DC['vmid'])}")

        _, out = ssh_key(LNX, f"getent ahostsv4 {FILE_SERVER} | head -1")
        d.record(out.startswith("172.16.20.21"), "during", "HQ names still resolve (second resolver: br-dc01)",
                 out or "no answer")
        d.logon_ok("during", "u.it01", "the KDC is br-dc01 over the tunnel")
        # Not "--active-server": it still named hq-dc01 (sssd updates it when it reconnects), while
        # Kerberos had already found br-dc01 through DNS SRV (first drill run). Online + a TGT is
        # the proof that the logon was a real one, not an offline logon from cached credentials.
        state = d.sssd_online()
        d.record(state == "Online", "during", "sssd on hq-lnx01 stays online (no cached-credential logon)", state)
        s, secs = d.until(lambda: d.dhcp_state(d.br), lambda v: v == "CommunicationInterrupted", 300, 10)
        d.record(secs is not None, "during", "detection: br-dc01 DHCP failover CommunicationInterrupted (still serving)", s)
        scopes = d.br.ps("(Get-DhcpServerv4Scope | ForEach-Object { \"$($_.ScopeId)=$($_.State)\" }) -join ', '")
        d.record(scopes.count("=Active") == 2, "during", "br-dc01 keeps serving both DHCP scopes", scopes)
        out = d.replicate_from(d.br, "hq-dc01")
        d.record("error" in out.lower() or "failed" in out.lower(), "during",
                 "detection: br-dc01 cannot replicate from hq-dc01", out.splitlines()[-1][:110] if out else "?")
    finally:
        d.event("RESTORE: start hq-dc01")
        if pve.status(HQ_DC["vmid"]) != "running":
            pve.start(HQ_DC["vmid"])
        secs = wait_port(HQ_DC["ip"], 5986)
        d.event(f"hq-dc01 answers WinRM after {secs:.0f} s")

    s, secs = d.until(lambda: d.sysvol_state(d.hq), lambda v: v == "4", 900, 20)
    d.record(secs is not None, "recovery", "hq-dc01: SYSVOL replicated folder Normal (DFSR state 4)",
             f"after {secs:.0f} s" if secs is not None else f"state {s}")
    d.recovered()
    d.logon_ok("recovery", "u.it01", "after the recovery")


def vpn_down(d: Drill) -> None:
    d.baseline()
    reach = d.lnx_tcp(BR_DC["ip"], 389)
    d.record(reach, "baseline", "hq-lnx01 reaches br-dc01 LDAP through the tunnel", "open" if reach else "closed")
    d.event("FAILURE: the site-to-site tunnel drops (WireGuard stopped on br-fw01)")
    stopped = time.time()
    try:
        # Not "configctl wireguard stop": without -a or an instance UUID the script only prints
        # its usage - and configctl still answers OK (found by the first run of this drill).
        ssh_key(BR_FW, f"{WG_CONTROL} -a stop", user="root")
        rc, _ = ssh_key(BR_FW, "ifconfig wg0", user="root")
        d.record(rc != 0, "during", "br-fw01: WireGuard stopped (wg0 gone)", "wg0 destroyed" if rc else "wg0 still exists")
        reach = d.lnx_tcp(BR_DC["ip"], 389)
        d.record(not reach, "during", "detection: HQ cannot reach br-dc01 (TCP 389)", "open" if reach else "closed")
        out = d.replicate_from(d.br, "hq-dc01")
        d.record("error" in out.lower() or "failed" in out.lower(), "during",
                 "detection: br-dc01 cannot replicate from hq-dc01", out.splitlines()[-1][:110] if out else "?")
        ok = d.br.ps("Add-Type -AssemblyName System.DirectoryServices.AccountManagement; "
                     f"(New-Object System.DirectoryServices.AccountManagement.PrincipalContext('Domain', 'br-dc01.{DOMAIN}'))"
                     f".ValidateCredentials('u.sales01', '{d.pw}', "
                     "[System.DirectoryServices.AccountManagement.ContextOptions]::Negotiate)")
        d.record(ok == "True", "during", "Branch: br-dc01 still authenticates branch users (u.sales01)",
                 f"ValidateCredentials={ok}")
        ip = d.br.ps(f"(Resolve-DnsName {FILE_SERVER} -Type A -Server localhost -DnsOnly).IPAddress")
        d.record(ip == "172.16.20.21", "during", "Branch: br-dc01 still answers DNS for the whole domain", ip)
        s, secs = d.until(lambda: d.dhcp_state(d.br), lambda v: v == "CommunicationInterrupted", 300, 10)
        d.record(secs is not None, "during", "detection: br-dc01 DHCP failover CommunicationInterrupted (still serving)",
                 f"{s} after {secs:.0f} s" if secs is not None else s)
        d.logon_ok("during", "u.it01", "HQ keeps its own KDC, hq-dc01")
    finally:
        d.event("RESTORE: configctl wireguard configure on br-fw01 (the runbook's command)")
        ssh_key(BR_FW, "configctl wireguard configure", user="root")
        restored = time.time()

    def handshake() -> int:
        _, out = ssh_key(BR_FW, "wg show wg0 latest-handshakes | awk '{print $2}' | head -1", user="root")
        return int(out or 0)
    hs, secs = d.until(handshake, lambda v: isinstance(v, int) and v >= int(restored), 300, 5)
    d.record(secs is not None, "recovery", "tunnel handshake after the restart",
             f"after {secs:.0f} s" if secs is not None else "no handshake in 5 min")
    d.event(f"tunnel up again; outage lasted {restored - stopped:.0f} s")
    reach = d.lnx_tcp(BR_DC["ip"], 389)
    d.record(reach, "recovery", "hq-lnx01 reaches br-dc01 again", "open" if reach else "closed")
    d.recovered()


def printer_offline(d: Drill) -> None:
    fs = Win(PRINT_SERVER["name"], PRINT_SERVER["ip"])
    q, dev = "BR-PRN01", PRINTERS["BR-PRN01"]

    def arrived(queue: str) -> list:
        rc, out = ssh_key(PRINTERS[queue], f"cat {JOBS_LOG} 2>/dev/null", user="root")
        return [json.loads(line)["file"] for line in out.splitlines() if line.startswith("{")] if rc == 0 else []

    def test_page(queue: str) -> str:
        return fs.ps(f"$p = Get-CimInstance Win32_Printer -Filter \"Name='{queue}'\"; "
                     "(Invoke-CimMethod -InputObject $p -MethodName PrintTestPage).ReturnValue")

    def queued(queue: str) -> list:
        out = fs.ps(f"Get-PrintJob -PrinterName {queue} | ForEach-Object {{ \"$($_.Id)=$($_.JobStatus)\" }}")
        return [line for line in out.splitlines() if line]

    def lands(queue: str, before: list, timeout: float = 120) -> tuple:
        return d.until(lambda: [f for f in arrived(queue) if f not in before], bool, timeout, 5)

    d.event("baseline: both queues empty, a test page reaches br-prn01")
    for name in PRINTERS:
        jobs = queued(name)
        d.record(not jobs, "baseline", f"{name}: queue empty", ", ".join(jobs) or "empty")
    before = arrived(q)
    rv = test_page(q)
    new, secs = lands(q, before)
    d.record(rv == "0" and secs is not None, "baseline", f"test page on {q} reaches its device",
             f"in {secs:.0f} s" if secs is not None else "nothing in 2 min")

    d.event(f"FAILURE: {q}'s device goes offline (print-device stopped on br-prn01)")
    stopped, survivors = time.time(), 0
    try:
        ssh_key(dev, "systemctl stop print-device", user="root")
        port = fs.ps(f"(Test-NetConnection {dev} -Port 9100 -WarningAction SilentlyContinue).TcpTestSucceeded")
        d.record(port == "False", "during", f"detection: hq-fs01 cannot open {dev}:9100", f"TcpTestSucceeded={port}")
        before = before + (new or [])  # what the device had before the outage
        test_page(q)
        test_page(q)
        jobs, secs = d.until(lambda: queued(q), lambda v: isinstance(v, list) and len(v) >= 2, 60, 5)
        time.sleep(30)
        jobs = queued(q)
        d.record(len(jobs) == 2, "during", f"detection: both jobs wait in the {q} queue (Get-PrintJob)", ", ".join(jobs) or "empty")
        status = fs.ps(f"(Get-Printer {q}).PrinterStatus")
        d.record(True, "during", f"detection: Get-Printer {q} PrinterStatus (recorded for the runbook)", status)
        other_before = arrived("HQ-PRN01")
        test_page("HQ-PRN01")
        _, secs = lands("HQ-PRN01", other_before)
        d.record(secs is not None, "during", "HQ-PRN01 keeps printing (one dead printer does not block the server)",
                 f"in {secs:.0f} s" if secs is not None else "nothing in 2 min")
        # Runbook: a job nobody wants any more is cancelled, not left to print when the printer returns.
        first = jobs[0].split("=")[0] if jobs else "0"
        second = jobs[1].split("=")[0] if len(jobs) > 1 else "0"
        fs.ps(f"Remove-PrintJob -PrinterName {q} -ID {first}")
        left = queued(q)
        # The job the port is sending cannot go at once: it is marked Deleting and stays until the
        # port gives up or the spooler restarts (measured: both outcomes occur, by timing).
        gone = not [j for j in left if j.startswith(f"{first}=") and "Deleting" not in j]
        d.record(gone, "during", f"runbook: stale job {first} cancelled (Remove-PrintJob: gone or Deleting)",
                 ", ".join(left) or "empty")
        # Runbook: a stuck queue gets a spooler restart. The cancelled job is always gone after it.
        # The waiting job usually survives (spool files on disk), but not always: measured 5 of 6
        # restarts kept it, and the one that lost it followed a cancel stuck in Deleting. So the
        # drill records what survived, and the recovery checks that every survivor prints.
        fs.ps("Restart-Service Spooler")
        time.sleep(15)
        left = queued(q)
        ids = [j.split("=")[0] for j in left]
        survivors = len(ids)
        d.record(first not in ids, "during", f"runbook: after a spooler restart the cancelled job {first} is gone",
                 f"left: {', '.join(left) or 'none'} (waiting job {second} {'survived' if second in ids else 'LOST - users must print again'})")
    finally:
        d.event("RESTORE: print-device started on br-prn01 (the printer is back)")
        ssh_key(dev, "systemctl start print-device", user="root")
        restored = time.time()

    if survivors:
        new, secs = lands(q, before, 300)
        time.sleep(10)  # a second, unexpected job would land right after the first
        new = [f for f in arrived(q) if f not in before]
        d.record(secs is not None and len(new) == survivors, "recovery",
                 "every job left in the queue prints by itself, the cancelled one never does",
                 f"{len(new)} of {survivors} job(s), first after {secs:.0f} s" if secs is not None else "nothing in 5 min")
    else:
        time.sleep(30)
        new = [f for f in arrived(q) if f not in before]
        d.record(not new, "recovery", "nothing was left to print, and the cancelled job never prints",
                 f"{len(new)} job(s) arrived")
    jobs, secs = d.until(lambda: queued(q), lambda v: v == [], 120, 5)
    d.record(secs is not None, "recovery", f"{q} queue empty again",
             (", ".join(jobs) or "empty") if isinstance(jobs, list) else str(jobs))
    d.event(f"printer back; outage lasted {restored - stopped:.0f} s")


SCENARIOS = {
    "dc-failure": (dc_failure, "DC failure: hq-dc01 down", "dc-failure.md",
                   "hq-dc01 - the PDC emulator, holder of all FSMO roles, HQ's DNS server and KDC - is shut down. "
                   "HQ must keep working on br-dc01 across the tunnel; then hq-dc01 is started and the domain must "
                   "converge."),
    "vpn-down": (vpn_down, "VPN down: site-to-site tunnel lost", "vpn-down.md",
                 "WireGuard is stopped on br-fw01: HQ and Branch lose each other. Each site must keep "
                 "authenticating, resolving and leasing addresses on its own DC; then the tunnel is restored and "
                 "the domain must converge."),
    "printer-offline": (printer_offline, "Printer offline: jobs stuck in the queue", "printing.md",
                        "br-prn01's device stops answering. Its jobs must wait in the queue on hq-fs01 while the "
                        "other printer keeps working; a stale job is cancelled, the spooler is restarted, and when "
                        "the device returns every job still queued must print by itself and the cancelled one never."),
}


def main(scenario: str, report_file: str) -> int:
    func, title, runbook, intro = SCENARIOS[scenario]
    d = Drill(scenario)
    try:
        func(d)
    except Exception as exc:  # noqa: BLE001 - reported, the failure was already undone
        d.record(False, "drill", "drill completed", f"{type(exc).__name__}: {str(exc)[:150]}")
    total = time.time() - d.t0
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no",
                       "--", ":/", ":(top,exclude)docs"],  # generated reports do not count
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    passed = len(d.rows) - d.failures
    with open(report_file, "w") as fh:
        fh.write(f"# Drill report - {title}\n\n")
        fh.write(f"Generated by `scripts/drill.sh {scenario}` on the live lab. {intro} "
                 f"Runbook: [{runbook}](../{runbook}).\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{passed}/{len(d.rows)} checks passed** in {total / 60:.0f} min\n\n")
        fh.write("## Timeline\n\n| Elapsed | Event |\n| --- | --- |\n")
        for t, text in d.events:
            fh.write(f"| {t} | {text} |\n")
        fh.write("\n## Checks\n\n| | Phase | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, phase, check, observed in d.rows:
            fh.write(f"| {'✅' if ok else '❌'} | {phase} | {check} | {' '.join(observed.replace('|', '/').split()) or '-'} |\n")
    print(f"--- {passed}/{len(d.rows)} passed in {total / 60:.0f} min - report: {report_file}")
    return 1 if d.failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in SCENARIOS:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
