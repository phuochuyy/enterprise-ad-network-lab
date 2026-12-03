#!/usr/bin/env python3
"""Weekly health check (issue #43): the evidence the weekly checklist of
docs/operations/maintenance-plan.md asks for, collected from the machines in one run. Read-only:
it changes nothing anywhere.

Every row carries the checklist item it is evidence for (W1..W11). Expectations and thresholds:
docs/operations/health-baseline.yml; contracts: docs/operations/contracts.yml. A host that is not
running (the lab runs in profiles) is SKIP, not FAIL; in production every host is always on.

Usage: weekly_health.py <report.md> <history.md>      (scripts/weekly-health-check.sh)
Exit code: 1 if any check FAILs.
"""
import base64
import datetime
import json
import os
import re
import subprocess
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tests", "lib"))
sys.path.insert(0, HERE)
import health_rules as R  # noqa: E402
import pve  # noqa: E402
from remote import Win, ssh_key  # noqa: E402

TODAY = datetime.date.today()
PDC = "hq-dc01"
REPO2 = os.path.join(ROOT, "..", "hyperv-ha-dr-lab")
AREAS = {"W1": "Backups", "W2": "Capacity", "W3": "Active Directory", "W4": "Patching", "W5": "Services and events",
         "W6": "Printing", "W7": "Firewalls and WAN", "W8": "Time", "W9": "Certificates", "W10": "Contracts",
         "W11": "Privileged access", "M2": "Account review (monthly)", "M3": "Compliance (monthly)",
         "M4": "Software (monthly)"}


def inventory() -> dict:
    """host -> {ip, vmid, groups} from ansible/inventory/lab.yml."""
    with open(os.path.join(ROOT, "ansible", "inventory", "lab.yml")) as fh:
        inv = yaml.safe_load(fh)
    hosts: dict = {}

    def walk(name: str, node: dict, parents: list[str]) -> None:
        for h, v in ((node or {}).get("hosts") or {}).items():
            e = hosts.setdefault(h, {"ip": None, "vmid": None, "groups": set()})
            e["groups"].update(parents + [name])
            if v:
                e["ip"] = v.get("ansible_host", e["ip"])
                e["vmid"] = v.get("pve_vmid", e["vmid"])
        for child, sub in ((node or {}).get("children") or {}).items():
            walk(child, sub, parents + [name])

    walk("all", inv["all"], [])
    return hosts


def vm_state(vmid: int) -> str:
    for kind in ("qemu", "lxc"):
        d = pve.api("GET", f"{kind}/{vmid}/status/current").get("data")
        if d:
            return d.get("status", "?")
    return "absent"


REMOTE = r"C:\ProgramData\LabHealth\weekly-health.ps1"
WIN_SCRIPT = r"""param([string]$ParamsJson)
$ErrorActionPreference = 'Stop'
$p = $ParamsJson | ConvertFrom-Json
$r = [ordered]@{}
$r.volumes = @(Get-Volume | Where-Object { $_.DriveType -eq 'Fixed' -and $_.DriveLetter -and $_.Size -gt 0 } |
    ForEach-Object { @{ name = "$($_.DriveLetter):"; size = $_.Size; free = $_.SizeRemaining } })
$hf = Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | Select-Object -First 1
$r.patch = if ($hf) { @{ date = $hf.InstalledOn.ToString('yyyy-MM-dd'); kb = $hf.HotFixID } } else { $null }
$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$r.build = "$($cv.CurrentBuild).$($cv.UBR)"
$r.reboot_pending = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
    (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')
$r.uptime_days = [math]::Round(((Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime).TotalDays, 1)
$r.certs = @(Get-ChildItem Cert:\LocalMachine\My | ForEach-Object {
    @{ subject = $_.Subject; days = [int][math]::Floor(($_.NotAfter - (Get-Date)).TotalDays); expires = $_.NotAfter.ToString('yyyy-MM-dd') } })
# Unexpected shutdowns and storage errors of the last 7 days (provider + id: ids alone are reused).
$want = @{ 'Microsoft-Windows-Kernel-Power' = @(41); 'EventLog' = @(6008); 'disk' = @(7, 51, 153); 'Ntfs' = @(55); 'Microsoft-Windows-Ntfs' = @(55) }
$ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 41, 6008, 7, 51, 153, 55; StartTime = (Get-Date).AddDays(-7) } -ErrorAction SilentlyContinue |
    Where-Object { $want.ContainsKey($_.ProviderName) -and $want[$_.ProviderName] -contains $_.Id })
$r.events = @($ev | Group-Object { "$($_.ProviderName) $($_.Id)" } | ForEach-Object { @{ event = $_.Name; count = $_.Count;
    last = ($_.Group | Sort-Object TimeCreated | Select-Object -Last 1).TimeCreated.ToString('yyyy-MM-dd HH:mm') } })
$r.services = @($p.services | ForEach-Object { $s = Get-Service -Name $_ -ErrorAction SilentlyContinue
    @{ name = $_; status = if ($s) { [string]$s.Status } else { 'missing' } } })
if ($p.pdc) {
    $line = w32tm /stripchart /computer:$($p.pdc) /samples:1 /dataonly 2>&1 | Select-Object -Last 1
    $r.time = if ("$line" -match ', ([+-][\d.]+)s') { [double]$Matches[1] } else { "$line" }
}
if (-not $p.pdc) {  # the PDC is the domain's clock: where does it get the time?
    $st = w32tm /query /status
    $last = ($st | Select-String 'Last Successful Sync Time: (.+)').Matches.Groups[1].Value.Trim()
    $r.ntp = @{ source = ($st | Select-String 'Source: (.+)').Matches.Groups[1].Value.Trim(); last = $last;
                age_h = try { [math]::Round(((Get-Date) - [datetime]::Parse($last)).TotalHours, 1) } catch { $null } }
}
# The DHCP server, not the cmdlet: RSAT puts the cmdlet on the admin workstation too (br-cl01, measured).
if (Get-Service DHCPServer -ErrorAction SilentlyContinue) {
    $r.dhcp = @(Get-DhcpServerv4ScopeStatistics | ForEach-Object { @{ scope = "$($_.ScopeId)"; pct = [double]$_.PercentageInUse; free = [int]$_.Free } })
}
if ($p.dc) {
    $tests = @($p.dcdiag)
    if ((Get-ADDomain).RIDMaster -like "$env:COMPUTERNAME.*") { $tests += 'RidManager' }
    $r.dcdiag = @($tests | ForEach-Object { $o = (dcdiag /q /s:localhost /test:$_ 2>&1 | Out-String).Trim()
        @{ test = $_; result = if ($o) { (($o -split "`r?`n" | Where-Object { $_.Trim() }) | Select-Object -First 2) -join ' / ' } else { '' } } })
    $rows = @(repadmin /showrepl localhost /csv | ConvertFrom-Csv)
    $r.replication = @{ links = $rows.Count; failures = [int](($rows | Measure-Object -Property 'Number of Failures' -Sum).Sum);
        last_success = ($rows | ForEach-Object { $_.'Last Success Time' } | Sort-Object | Select-Object -First 1) }
}
if ($p.accounts) {
    $r.groups = @($p.groups | ForEach-Object { @{ group = $_; members = @(Get-ADGroupMember -Identity $_ | ForEach-Object Name) } })
    $r.users = @(Get-ADUser -Filter * -Properties lastLogonTimestamp, whenCreated, PasswordNeverExpires, Description | ForEach-Object {
        @{ sam = $_.SamAccountName; enabled = $_.Enabled; created = $_.whenCreated.ToString('yyyy-MM-dd');
           last = if ($_.lastLogonTimestamp) { [datetime]::FromFileTime($_.lastLogonTimestamp).ToString('yyyy-MM-dd') } else { $null };
           never_expires = $_.PasswordNeverExpires; description = [string]$_.Description; dn = $_.DistinguishedName } })
}
if ($p.print) {
    $r.printers = @(Get-Printer | Where-Object Shared | ForEach-Object { @{ name = $_.Name; status = [string]$_.PrinterStatus;
        jobs = @(Get-PrintJob -PrinterName $_.Name | ForEach-Object { @{ id = $_.Id; user = $_.UserName; status = [string]$_.JobStatus;
            age_min = [int]((Get-Date) - $_.SubmittedTime).TotalMinutes } }) } })
    $r.devices = @($p.devices | ForEach-Object { $c = New-Object Net.Sockets.TcpClient
        $ok = $false; try { $ok = $c.ConnectAsync($_.ip, 9100).Wait(3000) -and $c.Connected } catch { $ok = $false } finally { $c.Close() }
        @{ name = $_.name; ip = $_.ip; port_9100 = $ok } })
}
$r | ConvertTo-Json -Depth 6 -Compress
"""


def run_script(win: Win, params: dict) -> dict:
    """Upload the collector (too long for one WinRM command line, about 8 KB) in chunks, run it, remove it."""
    data = base64.b64encode(WIN_SCRIPT.encode("utf-8")).decode()
    folder = REMOTE.rsplit("\\", 1)[0]
    win.ps(f"New-Item -ItemType Directory -Force '{folder}' | Out-Null; Remove-Item '{REMOTE}' -ErrorAction SilentlyContinue; exit 0")
    for i in range(0, len(data), 1500):
        win.ps(f"$b = [Convert]::FromBase64String('{data[i:i + 1500]}'); "
               f"$s = [IO.File]::Open('{REMOTE}', 'Append'); $s.Write($b, 0, $b.Length); $s.Close()")
    try:
        arg = json.dumps(params).replace("'", "''")
        # As a script block, not as a file: Windows 11's execution policy (Restricted) refuses files.
        return json.loads(win.ps(f"& ([scriptblock]::Create((Get-Content -Raw '{REMOTE}'))) -ParamsJson '{arg}'").splitlines()[-1])
    finally:
        win.ps(f"Remove-Item '{folder}' -Recurse -Force -ErrorAction SilentlyContinue; exit 0")


def main(report_file: str, history_file: str) -> int:
    with open(os.path.join(ROOT, "docs", "operations", "health-baseline.yml")) as fh:
        base = yaml.safe_load(fh)
    t = base["thresholds"]
    hosts = inventory()
    rows: list[tuple[str, str, str, str, str]] = []  # (status, item, check, host, observed)
    started = time.time()

    def add(status: str, item: str, check: str, host: str, observed: str) -> None:
        rows.append((status, item, check, host, " ".join(str(observed).replace("|", "/").split()) or "-"))
        print(f"    [{status}] {item} {host}: {check} - {observed}", flush=True)

    # --- the virtualization host and which machines run now
    print("--- Proxmox host and machine state", flush=True)
    running = {}
    for h, e in sorted(hosts.items()):
        if e["vmid"]:
            running[h] = vm_state(e["vmid"]) == "running"
    for s in pve.api("GET", "storage")["data"]:
        if s.get("active") and s.get("total"):
            free = 100 * (1 - s["used"] / s["total"])
            add(R.higher_is_better(free, t["disk_free_pct"]["warn"], t["disk_free_pct"]["fail"]), "W2",
                f"Proxmox storage {s['storage']} free", "pve", f"{free:.0f}% free of {s['total'] / 2**30:.0f} GiB")
    st = pve.api("GET", "status")["data"]
    add(R.OK, "W2", "Proxmox host memory and swap (guardrail: scripts/host/lab-mem.py)", "pve",
        f"RAM {st['memory']['used'] / st['memory']['total']:.0%} used, swap {st['swap']['used'] / max(st['swap']['total'], 1):.0%} used, "
        f"up {st['uptime'] / 86400:.1f} d")

    # --- Windows hosts
    for h, e in sorted(hosts.items()):
        if "windows" not in e["groups"]:
            continue
        print(f"--- {h}", flush=True)
        if not running.get(h):
            add(R.SKIP, "W2", "host checks", h, "not running (not in the current lab profile)")
            continue
        g = e["groups"]
        params = {"services": sorted({s for grp, ss in base["services"].items() if grp in g for s in ss}),
                  "pdc": None if h == PDC else f"{PDC}.corp.huylab.internal",
                  "dc": "domain_controllers" in g, "dcdiag": base["dcdiag_tests"],
                  "accounts": h == PDC, "groups": list(base["privileged_groups"]),
                  "print": "print_servers" in g,
                  "devices": [{"name": d, "ip": hosts[d]["ip"]} for d in sorted(hosts) if "print_devices" in hosts[d]["groups"]]}
        try:
            d = run_script(Win(h, e["ip"]), params)
        except Exception as exc:  # unreachable host: that is the finding
            add(R.FAIL, "W5", "reachable over WinRM", h, str(exc)[:120])
            continue
        for v in d["volumes"]:
            free = 100 * v["free"] / v["size"]
            add(R.higher_is_better(free, t["disk_free_pct"]["warn"], t["disk_free_pct"]["fail"]), "W2",
                f"volume {v['name']} free", h, f"{free:.0f}% free ({v['free'] / 2**30:.1f} of {v['size'] / 2**30:.0f} GiB)")
        if d["patch"]:
            days = (TODAY - datetime.date.fromisoformat(d["patch"]["date"])).days
            add(R.lower_is_better(days, t["days_since_patch"]["warn"], t["days_since_patch"]["fail"]), "W4",
                "days since the newest update", h, f"{days} d ({d['patch']['kb']}, {d['patch']['date']}), build {d['build']}")
        else:
            add(R.WARN, "W4", "days since the newest update", h, f"no dated update found, build {d['build']}")
        add(R.WARN if d["reboot_pending"] else R.OK, "W4", "no reboot pending", h,
            f"reboot pending, up {d['uptime_days']} d" if d["reboot_pending"] else f"none, up {d['uptime_days']} d")
        down = [f"{s['name']} {s['status']}" for s in d["services"] if s["status"] != "Running"]
        add(R.FAIL if down else R.OK, "W5", "required services running", h,
            ", ".join(down) or ", ".join(s["name"] for s in d["services"]) or "none required")
        ev = ", ".join(f"{x['event']} x{x['count']} (last {x['last']})" for x in d["events"])
        add(R.WARN if ev else R.OK, "W5", "no unexpected shutdown or disk error in 7 days", h, ev or "none")
        if "time" in d:
            if isinstance(d["time"], (int, float)):
                add(R.lower_is_better(abs(d["time"]), t["time_offset_s"]["warn"], t["time_offset_s"]["fail"]), "W8",
                    f"clock offset to the PDC ({PDC})", h, f"{d['time']:+.3f} s")
            else:
                add(R.FAIL, "W8", f"clock offset to the PDC ({PDC})", h, d["time"][:100])
        if "ntp" in d:
            n = d["ntp"]
            local = "Local CMOS" in n["source"] or "Free-running" in n["source"]
            age = n["age_h"] if n["age_h"] is not None else 1e9
            add(R.FAIL if local else R.lower_is_better(age, 24, 72), "W8", "the PDC synchronizes from an NTP source", h,
                f"source {n['source']}, last sync {n['last']} ({age:.1f} h ago)")
        for sc in d.get("dhcp", []):
            add(R.lower_is_better(sc["pct"], t["dhcp_in_use_pct"]["warn"], t["dhcp_in_use_pct"]["fail"]), "W2",
                f"DHCP scope {sc['scope']} addresses in use", h, f"{sc['pct']:.0f}% in use, {sc['free']} free")
        soon = sorted(d["certs"], key=lambda c: c["days"])
        if soon:
            c = soon[0]
            add(R.higher_is_better(c["days"], t["cert_days_left"]["warn"], t["cert_days_left"]["fail"]), "W9",
                "computer certificates valid (the one expiring first)", h,
                f"{c['subject'][:50]} expires {c['expires']} ({c['days']} d); {len(soon)} certificate(s)")
        for x in d.get("dcdiag", []):
            add(R.FAIL if x["result"] else R.OK, "W3", f"dcdiag {x['test']}", h, x["result"] or "passed")
        if "replication" in d:
            rp = d["replication"]
            add(R.FAIL if rp["failures"] else R.OK, "W3", "inbound replication", h,
                f"{rp['links']} link(s), {rp['failures']} failure(s), oldest last success {rp['last_success']}")
        if "groups" in d:
            for grp in d["groups"]:
                status, obs = R.group_diff(grp["members"], base["privileged_groups"][grp["group"]])
                add(status, "W11", f"members of {grp['group']} as in the baseline", h, obs)
            account_review(d["users"], base, t, add)
        if "printers" in d:
            for p in d["printers"]:
                stuck = [j for j in p["jobs"] if j["age_min"] > t["print_job_age_min"]]
                add(R.WARN if stuck else R.OK, "W6", f"queue {p['name']}: no job older than {t['print_job_age_min']} min", h,
                    "; ".join(f"job {j['id']} {j['status']} {j['age_min']} min" for j in stuck) or f"{len(p['jobs'])} job(s) waiting")
            for dev in d["devices"]:
                add(R.OK if dev["port_9100"] else R.FAIL, "W6", f"print server reaches {dev['name']} on 9100", h, dev["ip"])

    # --- Linux server
    for h, e in sorted(hosts.items()):
        if "linux_servers" not in e["groups"]:
            continue
        print(f"--- {h}", flush=True)
        if not running.get(h):
            add(R.SKIP, "W2", "host checks", h, "not running (not in the current lab profile)")
            continue
        rc, out = ssh_key(e["ip"], "df -P / | awk 'NR==2 {print $2, $4}'; test -f /var/run/reboot-required && echo REBOOT || echo NOREBOOT; "
                                   "zgrep -h '^Start-Date' /var/log/apt/history.log* 2>/dev/null | sort | tail -1; "
                                   "echo $(systemctl is-active sssd) $(timedatectl show -p NTPSynchronized --value)")
        if rc:
            add(R.FAIL, "W5", "reachable over SSH", h, out[-100:])
            continue
        lines = out.splitlines()
        size, avail = (int(x) for x in lines[0].split())
        add(R.higher_is_better(100 * avail / size, t["disk_free_pct"]["warn"], t["disk_free_pct"]["fail"]), "W2",
            "root file system free", h, f"{100 * avail / size:.0f}% free ({avail / 2**20:.1f} of {size / 2**20:.0f} GiB)")
        m = re.search(r"(\d{4}-\d{2}-\d{2})", lines[2] if len(lines) > 2 else "")
        if m:
            days = (TODAY - datetime.date.fromisoformat(m.group(1))).days
            add(R.lower_is_better(days, t["days_since_patch"]["warn"], t["days_since_patch"]["fail"]), "W4",
                "days since the last apt run", h, f"{days} d ({m.group(1)})")
        add(R.WARN if lines[1] == "REBOOT" else R.OK, "W4", "no reboot pending", h, "reboot required" if lines[1] == "REBOOT" else "none")
        svc = lines[3] if len(lines) > 3 else "?"
        add(R.OK if svc == "active yes" else R.FAIL, "W5", "sssd (domain logon) active, clock synchronized (NTP)", h,
            f"sssd {svc.split()[0]}, NTPSynchronized={svc.split()[-1]}")

    # --- printers (containers) and firewalls
    for h, e in sorted(hosts.items()):
        if "print_devices" in e["groups"]:
            if not running.get(h):
                add(R.SKIP, "W6", "printer device", h, "not running (not in the current lab profile)")
                continue
            d = pve.api("GET", f"lxc/{e['vmid']}/status/current")["data"]
            free = 100 * (1 - d["disk"] / d["maxdisk"])
            add(R.higher_is_better(free, t["disk_free_pct"]["warn"], t["disk_free_pct"]["fail"]), "W2",
                "printer container disk free (job log)", h, f"{free:.0f}% free")
        if "firewalls" in e["groups"]:
            print(f"--- {h}", flush=True)
            if not running.get(h):
                add(R.SKIP, "W7", "firewall", h, "not running")
                continue
            rc, out = ssh_key(e["ip"], "df -k / | awk 'NR==2 {print $2, $4}'; opnsense-version -v; "
                                       "ls -t /conf/backup | head -1; ls /conf/backup | wc -l; "
                                       "/usr/local/sbin/pluginctl -r return_gateways_status", user="root")
            if rc:
                add(R.FAIL, "W7", "reachable over SSH", h, out[-100:])
                continue
            lines = out.splitlines()
            size, avail = (int(x) for x in lines[0].split())
            add(R.higher_is_better(100 * avail / size, t["disk_free_pct"]["warn"], t["disk_free_pct"]["fail"]), "W2",
                "file system free", h, f"{100 * avail / size:.0f}% free, OPNsense {lines[1]}")
            gws = json.loads("\n".join(lines[4:])).get("dpinger", {})
            bad = [f"{n} {g.get('status')}" for n, g in gws.items() if g.get("status") not in ("none", "online")]
            add(R.FAIL if bad else R.OK, "W7", "gateways up (dpinger)", h,
                ", ".join(bad) or ", ".join(f"{n} up" for n in gws) or "no gateway monitored")
            m = re.search(r"config-(\d+)", lines[2])
            when = datetime.datetime.fromtimestamp(int(m.group(1))).strftime("%Y-%m-%d") if m else "?"
            add(R.OK, "W7", "configuration history kept on the firewall", h,
                f"{lines[3].strip()} versions, newest {when}; the repo holds the reviewed copy (playbooks/firewalls-export.yml)")

    # --- backups (repo 2) and the monthly reports
    hist = os.path.join(REPO2, "docs", "backup", "verify-history.md")
    if os.path.exists(hist):
        last = [ln for ln in open(hist).read().splitlines() if re.match(r"^\| \d{4}-\d{2}-\d{2}", ln)][-1:]
        if last:
            cells = [c.strip() for c in last[0].strip("|").split("|")]
            days = (TODAY - datetime.date.fromisoformat(cells[0][:10])).days
            ok = "PASS" in last[0]
            add(R.FAIL if not ok else R.lower_is_better(days, t["restore_verify_days"], t["restore_verify_days"] * 2), "W1",
                "newest automated restore verification (hyperv-ha-dr-lab)", "hq-bkp01",
                f"{cells[0]} {cells[2]}: {cells[-1]} ({days} d ago)")
    else:
        add(R.SKIP, "W1", "restore verification history", "hq-bkp01", "hyperv-ha-dr-lab not checked out next to this repo")
    for item, name, path, key in (("M3", "CIS compliance report", "docs/hardening/compliance-report.md", "compliance"),
                                  ("M4", "software inventory", "docs/clients/software-inventory.md", "software_inventory")):
        m = re.search(r"^- (?:Run|Generated): (\d{4}-\d{2}-\d{2})", open(os.path.join(ROOT, path)).read(), re.M)
        days = R.age_days(datetime.date.fromisoformat(m.group(1)) if m else None, TODAY)
        lim = t["report_age_days"][key]
        add(R.WARN if days is None or days > lim else R.OK, item, f"{name} younger than {lim} days", "repo",
            f"{path}: {m.group(1) if m else '?'} ({days} d)")

    with open(os.path.join(ROOT, "docs", "operations", "contracts.yml")) as fh:
        for k in yaml.safe_load(fh)["contracts"]:
            status, obs = R.contract(TODAY, k["renewal"], k["notice_days"], t["contract_warn_days"], k.get("renewal_decision"))
            add(status, "W10", f"{k['service'][:60]} ({k['vendor']})", k["owner"], obs)

    write(report_file, history_file, rows, time.time() - started)
    return 1 if any(r[0] == R.FAIL for r in rows) else 0


def account_review(users: list[dict], base: dict, t: dict, add) -> None:
    leavers = [u for u in users if ",OU=Leavers," in u["dn"]]
    due = []
    for u in leavers:
        m = re.search(r"Left (\d{4}-\d{2}-\d{2})", u["description"])
        if m and R.leaver_due(datetime.date.fromisoformat(m.group(1)), TODAY, t["leaver_retention_days"]):
            due.append(f"{u['sam']} ({m.group(1)})")
    add(R.WARN if due else R.OK, "M2", f"leavers past the {t['leaver_retention_days']}-day retention (delete them)", PDC,
        ", ".join(due) or f"{len(leavers)} in OU=Leavers, none due")
    exempt = set(base["stale_exempt"])
    stale = [f"{u['sam']} (last {u['last'] or 'never'})" for u in users
             if u["enabled"] and u["sam"] not in exempt and ",OU=Leavers," not in u["dn"]
             and R.stale(datetime.date.fromisoformat(u["last"]) if u["last"] else None,
                         datetime.date.fromisoformat(u["created"]), TODAY, t["stale_account_days"])]
    add(R.WARN if stale else R.OK, "M2", f"enabled accounts unused for {t['stale_account_days']} days", PDC,
        ", ".join(stale) or "none")
    allowed = base["password_never_expires"]
    bad = [u["sam"] for u in users if u["enabled"] and u["never_expires"] and u["sam"] not in allowed]
    add(R.FAIL if bad else R.OK, "M2", "password never expires: only the accounts listed with a reason", PDC,
        ", ".join(bad) or f"{sum(1 for u in users if u['enabled'] and u['never_expires'])} account(s), all listed")


def write(report_file: str, history_file: str, rows: list, elapsed: float) -> None:
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    counts = {s: sum(1 for r in rows if r[0] == s) for s in R.ORDER}
    now = datetime.datetime.now().astimezone()
    icon = {R.OK: "✅", R.WARN: "⚠️", R.FAIL: "❌", R.SKIP: "⏭️"}
    with open(report_file, "w") as fh:
        fh.write("# Weekly health check\n\n")
        fh.write("Generated by `scripts/weekly-health-check.sh` (issue #43): the evidence for the weekly checklist of "
                 "[maintenance-plan.md](maintenance-plan.md), read from the machines. Expectations: "
                 "[health-baseline.yml](health-baseline.yml). History: [health-history.md](health-history.md).\n\n")
        fh.write(f"- Run: {now:%Y-%m-%d %H:%M %Z} - commit `{commit}` - {elapsed / 60:.0f} min\n")
        fh.write(f"- Result: **{R.worst(r[0] for r in rows)}**: " + ", ".join(f"{counts[s]} {s}" for s in R.ORDER) + "\n")
        fh.write("- What to do with a WARN or FAIL: the row's checklist item in the plan names the runbook and the owner. "
                 "Record the action in the ticket and in the history.\n")
        for item, area in AREAS.items():
            sel = [r for r in rows if r[1] == item]
            if not sel:
                continue
            fh.write(f"\n## {item} {area}\n\n| | Host | Check | Observed |\n| --- | --- | --- | --- |\n")
            for status, _, check, host, obs in sorted(sel, key=lambda r: (R.ORDER.index(r[0]), r[3])):
                fh.write(f"| {icon[status]} {status} | {host} | {check} | {obs} |\n")
    marker = "<!-- health-history:rows -->"
    # rstrip: a cut that ends on a space left "  |", which markdownlint rejects (MD060).
    findings = "; ".join(f"{r[1]} {r[3]}: {r[2]}" for r in rows if r[0] in (R.FAIL, R.WARN))[:300].rstrip() or "none"
    line = (f"| {now:%Y-%m-%d %H:%M} | `{commit}` | {R.worst(r[0] for r in rows)} | {counts[R.FAIL]} | {counts[R.WARN]} | "
            f"{counts[R.OK]} | {counts[R.SKIP]} | {findings.replace('|', '/')} |")
    text = open(history_file).read() if os.path.exists(history_file) else (
        "# Weekly health check history\n\nOne row per run of `scripts/weekly-health-check.sh`, newest last. The latest "
        "report: [weekly-health-report.md](weekly-health-report.md).\n\n"
        "| Run | Commit | Result | FAIL | WARN | OK | SKIP | Findings |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n" + marker + "\n")
    with open(history_file, "w") as fh:
        fh.write(text.replace(marker, line + "\n" + marker))
    print(f"--- {R.worst(r[0] for r in rows)}: " + ", ".join(f"{counts[s]} {s}" for s in R.ORDER) + f" - report: {report_file}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
