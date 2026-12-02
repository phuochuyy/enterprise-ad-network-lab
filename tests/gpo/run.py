#!/usr/bin/env python3
"""GPO baseline test (tests/gpo/logon.yml) on the Windows 11 client br-cl01.

1. Computer side: the workstation baseline GPO applies (gpresult) and its registry values exist.
2. Password policy on the domain, and lockout: exactly at the threshold, at the PDC, with the
   right password refused; then from the client once the lockout reached its site's DC.
   The account is unlocked after.
3. For each user: one real interactive logon (AutoLogonCount=1 - Windows clears the stored
   one logon only), wait for the desktop, then read the user's mapped drives
   (HKU\\<SID>\\Network) and applied user GPOs. Item-level targeting must give exactly the
   expected letters. The user is logged off before the next one.
4. Printing (#39), in the same logon: the user's printer connections and default printer
   (HKU\\<SID>\\Printers), then, AS the user (a scheduled task in their session), a test page on
   the default printer - it must reach that printer's device, and the print server's audit log
   (event 307) must name the user - and a connection to the other site's printer, which must be
   refused.
   Windows 11 does NOT delete DefaultPassword when AutoLogonCount reaches 0 (observed on the
   first run), so the test removes the autologon credentials itself after every logon - and in
   a finally block if anything fails - and checks they are gone.

Everything runs over WinRM (HTTPS, NTLM) as the domain Administrator (LAPS owns the local one). Writes a report.

Usage: run.py <logon.yml> <report.md>
"""
import datetime
import json
import os
import subprocess
import sys
import time

import winrm
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
from remote import ssh_key  # noqa: E402
SECRETS = os.path.expanduser("~/.config/lab/secrets.json")
WINLOGON = r"HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon"


class Host:
    def __init__(self, ip: str, password: str):
        self.ip, self.password = ip, password

    def ps(self, script: str, timeout: int = 120) -> str:
        s = winrm.Session(f"https://{self.ip}:5986/wsman", auth=("CORP\\Administrator", self.password),
                          transport="ntlm", server_cert_validation="ignore",
                          operation_timeout_sec=timeout, read_timeout_sec=timeout + 30)
        r = s.run_ps(script)
        if r.status_code != 0:
            raise RuntimeError(f"{self.ip}: {r.std_err.decode(errors='replace')[-500:]}")
        return r.std_out.decode(errors="replace").strip()

    def wait_up(self, timeout: float = 900) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.ps("'up'") == "up":
                    return
            except Exception:
                pass
            time.sleep(15)
        raise RuntimeError(f"{self.ip}: WinRM not back within {timeout:.0f}s")

    def reboot(self) -> None:
        boot = self.ps("(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')")
        self.ps("shutdown.exe /r /t 5 /f /d p:4:1 /c 'GPO logon test'")
        deadline = time.time() + 900
        while time.time() < deadline:
            time.sleep(20)
            try:
                if self.ps("(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString('o')") != boot:
                    return
            except Exception:
                pass
        raise RuntimeError(f"{self.ip}: did not reboot")


def clear_autologon(client: "Host") -> None:
    client.ps(f"Remove-ItemProperty '{WINLOGON}' -Name DefaultPassword -ErrorAction SilentlyContinue; "
              f"Set-ItemProperty '{WINLOGON}' -Name AutoAdminLogon -Value '0'")


def as_user(client: "Host", domain: str, user: str, script: str, timeout: int = 180) -> dict:
    """Run PowerShell AS the logged-on user, in their session: a scheduled task with an interactive
    principal needs no password. The script returns an object; it comes back as JSON."""
    import base64
    out = f"C:\\ProgramData\\LabTest\\{user}.json"
    # The output file is written last, also on error: its presence means the task is done.
    body = (f"$ErrorActionPreference = 'Stop'; try {{ $r = & {{ {script} }} }} catch {{ $r = @{{ error = $_.Exception.Message }} }}; "
            f"$r | ConvertTo-Json -Depth 4 -Compress | Set-Content -Encoding UTF8 -Path '{out}'")
    enc = base64.b64encode(body.encode("utf-16-le")).decode()
    task = f"LabTest-{user}"
    client.ps(f"New-Item -ItemType Directory -Force C:\\ProgramData\\LabTest | Out-Null; if (Test-Path '{out}') {{ Remove-Item '{out}' }}; "
              f"$a = New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -WindowStyle Hidden -EncodedCommand {enc}'; "
              f"$p = New-ScheduledTaskPrincipal -UserId '{domain}\\{user}' -LogonType Interactive; "
              f"Register-ScheduledTask -TaskName '{task}' -Action $a -Principal $p -Force | Out-Null; Start-ScheduledTask -TaskName '{task}'")
    try:
        deadline, text = time.time() + timeout, ""
        while not text and time.time() < deadline:
            time.sleep(5)
            text = client.ps(f"if (Test-Path '{out}') {{ Get-Content -Raw '{out}' }}")
        return json.loads(text) if text else {"error": "no output (task result "
                                              + client.ps(f"(Get-ScheduledTaskInfo -TaskName '{task}').LastTaskResult") + ")"}
    finally:
        # Guarded, not -ErrorAction SilentlyContinue: an error still makes powershell.exe exit 1.
        client.ps(f"if (Get-ScheduledTask -TaskName '{task}' -ErrorAction Ignore) {{ Unregister-ScheduledTask -TaskName '{task}' -Confirm:$false }}; "
                  f"if (Test-Path '{out}') {{ Remove-Item '{out}' }}; exit 0")


def device_jobs(t: dict, printer: str) -> list:
    rc, out = ssh_key(t["print_devices"][printer], f"cat {t['print_jobs_log']} 2>/dev/null", user="root")
    return [json.loads(line) for line in out.splitlines() if line.startswith("{")] if rc == 0 else []


def check_printing(t: dict, client: "Host", server: "Host", logon: dict, sid: str, record) -> None:
    user, unc = logon["user"], f"\\\\{t['print_server']['fqdn']}\\"
    # The logon script runs next to the desktop, not before it: wait until it logged its default.
    # No session (the logon failed): no Volatile Environment, so no log - not an error of the test.
    script_log = (f"$v = (Get-ItemProperty 'Registry::HKEY_USERS\\{sid}\\Volatile Environment' -ErrorAction Ignore).LOCALAPPDATA; "
                  "if ($v -and (Test-Path (Join-Path $v 'Corp\\printers.log'))) { Get-Content (Join-Path $v 'Corp\\printers.log') -Tail 20 }; "
                  "exit 0")
    deadline, log = time.time() + 180, ""
    while time.time() < deadline and "default " not in log and "FAILED" not in log:
        time.sleep(10)
        log = client.ps(script_log)
    conns = client.ps(f"$k = 'Registry::HKEY_USERS\\{sid}\\Printers\\Connections'; "
                      f"if (Test-Path $k) {{ (Get-ChildItem $k).PSChildName -join ';' }}")
    got = sorted(c.split(",")[-1].upper() for c in conns.split(";") if c)
    record("FAILED" not in log and "default " in log, user, "logon script Connect-Printers.ps1 ran without errors",
           " / ".join(line.split(" ", 1)[-1] for line in log.splitlines()[-3:]) or "no log in 3 min")
    record(got == sorted(p.upper() for p in logon["printers"]), user, f"printers exactly {', '.join(logon['printers'])}",
           ", ".join(got) or "none")
    dev = client.ps(f"(Get-ItemProperty 'Registry::HKEY_USERS\\{sid}\\Software\\Microsoft\\Windows NT\\CurrentVersion\\Windows' "
                    "-ErrorAction SilentlyContinue).Device")
    default = dev.split(",")[0].rsplit("\\", 1)[-1] if dev else ""
    record(default.upper() == logon["default"].upper(), user, f"default printer {logon['default']}", dev.split(",")[0] or "none")

    before = {j["file"] for j in device_jobs(t, logon["default"])}
    since = server.ps("(Get-Date).ToUniversalTime().ToString('o')")
    page = as_user(client, t["domain"], user,
                   "$p = Get-CimInstance Win32_Printer -Filter 'Default=TRUE'; "
                   "$res = Invoke-CimMethod -InputObject $p -MethodName PrintTestPage; "
                   "@{ printer = $p.Name; result = $res.ReturnValue }")
    record(page.get("result") == 0, user, "test page sent as the user", f"{page.get('printer', page.get('error'))}: "
           f"PrintTestPage={page.get('result')}")
    new, deadline = [], time.time() + 120
    while not new and time.time() < deadline:
        time.sleep(5)
        new = [j for j in device_jobs(t, logon["default"]) if j["file"] not in before]
    ok = bool(new) and all(j["peer"] == t["print_server"]["ip"] and j["bytes"] > 0 and j["complete"] for j in new)
    record(ok, user, f"the job reached {logon['default']}'s device, from the print server",
           "; ".join(f"{j['bytes']} B from {j['peer']}" + (f", PJL user {j['pjl_user']}" if j.get("pjl_user") else "") for j in new)
           or "nothing arrived in 120 s")
    audit = server.ps("Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-PrintService/Operational'; Id=307; "
                      f"StartTime=[datetime]::Parse('{since}').ToLocalTime()}} -ErrorAction SilentlyContinue | "
                      f"Where-Object {{ $_.Properties[2].Value -eq '{user}' }} | Select-Object -First 1 | "
                      "ForEach-Object { \"$($_.Properties[2].Value) printed on $($_.Properties[4].Value) via $($_.Properties[5].Value)\" }; "
                      "exit 0")  # no event at all leaves $? false, and powershell.exe would exit 1
    record(logon["default"] in audit, user, "print server audit log (event 307) names the user and the printer",
           audit or "no event 307 for the user")
    if logon.get("denied"):
        res = as_user(client, t["domain"], user,
                      f"try {{ Add-Printer -ConnectionName '{unc}{logon['denied']}'; @{{ connected = $true }} }} "
                      "catch { @{ connected = $false; error = $_.Exception.Message } }")
        record(res.get("connected") is False, user, f"no connection to {logon['denied']} (no print permission)",
               (res.get("error") or ("CONNECTED" if res.get("connected") else str(res)))[:100])
        if res.get("connected"):
            as_user(client, t["domain"], user, f"Remove-Printer -Name '{unc}{logon['denied']}'; @{{}}")


def run_logons(t: dict, client: "Host", user_pw: str, record, server: "Host") -> None:
    for logon in t["logons"]:
        check_logon(t, client, server, logon, user_pw, record)


def check_logon(t: dict, client: "Host", server: "Host", logon: dict, user_pw: str, record) -> None:
    """One real interactive logon of logon["user"] on the client, and every check of its session:
    drives, user GPOs, printers (when the logon lists them). Also used by the joiner test (#44)."""
    user = logon["user"]
    print(f"--- interactive logon {t['domain']}\\{user}", flush=True)
    client.ps(f"Set-ItemProperty '{WINLOGON}' -Name AutoAdminLogon -Value '1'; "
              f"Set-ItemProperty '{WINLOGON}' -Name DefaultDomainName -Value '{t['domain']}'; "
              f"Set-ItemProperty '{WINLOGON}' -Name DefaultUserName -Value '{user}'; "
              f"Set-ItemProperty '{WINLOGON}' -Name DefaultPassword -Value '{user_pw}'; "
              f"Set-ItemProperty '{WINLOGON}' -Name AutoLogonCount -Value 1 -Type DWord")
    client.reboot()
    client.wait_up()
    deadline, desktop = time.time() + 600, False
    while time.time() < deadline and not desktop:
        desktop = client.ps(f"[bool](Get-Process explorer -IncludeUserName -ErrorAction SilentlyContinue | "
                            f"Where-Object UserName -eq '{t['domain']}\\{user}')") == "True"
        time.sleep(10)
    record(desktop, user, "interactive logon reached the desktop", "explorer.exe running as the user")
    # Type 2 = authenticated by a DC now, with the user's current groups; 11 = cached
    # credentials, whose token holds the groups of the previous logon (SyncForegroundPolicy).
    ltype = client.ps("$e = Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4624; StartTime=(Get-Date).AddMinutes(-15)} "
                      f"-ErrorAction SilentlyContinue | Where-Object {{ $_.Properties[5].Value -eq '{user}' -and "
                      "$_.Properties[8].Value -in 2,11 } | Select-Object -First 1; "
                      "if ($e) { $e.Properties[8].Value }; exit 0")
    record(ltype == "2", user, "logon authenticated by a DC (type 2), not cached credentials (type 11)",
           f"logon type {ltype or '?'}")
    time.sleep(30)  # let user policy processing finish after the shell starts
    sid = client.ps(f"(New-Object Security.Principal.NTAccount('{t['domain']}','{user}'))"
                    f".Translate([Security.Principal.SecurityIdentifier]).Value")
    drives = json.loads(client.ps(
        f"$k = 'Registry::HKEY_USERS\\{sid}\\Network'; $m = @{{}}; "
        f"if (Test-Path $k) {{ Get-ChildItem $k | ForEach-Object {{ $m[$_.PSChildName.ToUpper()] = "
        f"(Get-ItemProperty $_.PSPath).RemotePath }} }}; $m | ConvertTo-Json -Compress") or "{}")
    want = {k: f"{t['namespace']}\\{v}" for k, v in logon["drives"].items()}
    ok = {k: v.lower() for k, v in drives.items()} == {k: v.lower() for k, v in want.items()}
    record(ok, user, f"drives exactly {', '.join(f'{k}:' for k in sorted(want))}",
           ", ".join(f"{k}: {v}" for k, v in sorted(drives.items())) or "none")
    gp = client.ps(f"gpresult /user {t['domain']}\\{user} /scope user /r")
    record(t["user_gpo"] in gp, user, f"GPO {t['user_gpo']} applied", "gpresult /scope user")
    if logon.get("printers"):
        record(t["print_user_gpo"] in gp, user, f"GPO {t['print_user_gpo']} applied", "gpresult /scope user")
        check_printing(t, client, server, logon, sid, record)
    clear_autologon(client)
    cleared = client.ps(f"[bool](Get-ItemProperty '{WINLOGON}' -Name DefaultPassword -ErrorAction SilentlyContinue)")
    record(cleared == "False", user, "autologon credentials removed after the logon", f"DefaultPassword present={cleared}")
    client.ps("quser 2>$null | Select-String 'console' | ForEach-Object { logoff (($_ -split '\\s+')[2]) }; "
              "Start-Sleep -Seconds 10")


def main(test_file: str, report_file: str) -> int:
    with open(test_file) as fh:
        t = yaml.safe_load(fh)
    with open(SECRETS) as fh:
        sec = json.load(fh)
    client, dc = Host(t["client"]["ip"], sec["admin_password"]), Host(t["dc"]["ip"], sec["admin_password"])
    client_dc = Host(t["client_dc"]["ip"], sec["admin_password"])
    server = Host(t["print_server"]["ip"], sec["admin_password"])
    user_pw = sec["ad_test_user_password"]
    rows, failures = [], 0
    started = time.time()

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    print("--- computer side", flush=True)
    client.wait_up()
    client.ps("gpupdate /target:computer /force | Out-Null", timeout=300)
    applied = client.ps("gpresult /scope computer /r")
    record(t["computer_gpo"] in applied, "computer", f"GPO {t['computer_gpo']} applied", "gpresult /scope computer")
    for v in t["computer_values"]:
        got = client.ps(f"(Get-ItemProperty -Path '{v['key']}' -ErrorAction SilentlyContinue).{v['name']}")
        record(got == str(v["value"]), "computer", f"{v['name']} = {v['value']}", f"got {got or 'missing'}")

    print("--- password and lockout policy", flush=True)
    pol = json.loads(dc.ps("Get-ADDefaultDomainPasswordPolicy | Select-Object MinPasswordLength, ComplexityEnabled, "
                           "LockoutThreshold | ConvertTo-Json"))
    for k, want in t["password_policy"].items():
        record(str(pol[k]) == str(want), "domain", f"{k} = {want}", f"got {pol[k]}")
    lock = t["lockout_user"]
    threshold = int(t["password_policy"]["LockoutThreshold"])
    # 1. The policy, exactly, at the PDC (where lockout is decided): ValidateCredentials binds
    #    straight to it. Bad passwords sent from the client through an SMB server were not
    #    counted reliably (one in five sometimes missing - the pass-through path is not
    #    controlled by the test), so the threshold is proven here, deterministically.
    probe = (
        "Add-Type -AssemblyName System.DirectoryServices.AccountManagement; "
        f"Unlock-ADAccount {lock}; "
        f"$ctx = New-Object System.DirectoryServices.AccountManagement.PrincipalContext('Domain', '{t['dc']['name']}'); "
        "$neg = [System.DirectoryServices.AccountManagement.ContextOptions]::Negotiate; "
        f"$states = foreach ($i in 1..{threshold}) {{ [void]$ctx.ValidateCredentials('{lock}', \"Wrong-$i-$(Get-Random)\", $neg); "
        f"(Get-ADUser {lock} -Properties LockedOut -Server {t['dc']['name']}).LockedOut }}; "
        f"$right = $ctx.ValidateCredentials('{lock}', '{user_pw}', $neg); "
        "@{ states = @($states | ForEach-Object { [bool]$_ }); right = $right } | ConvertTo-Json -Compress"
    )
    res = json.loads(dc.ps(probe))
    states = res["states"]
    record(not any(states[:-1]), "domain", f"{lock} not locked after {threshold - 1} bad passwords",
           f"locked after each attempt: {states}")
    record(states[-1] is True, "domain", f"{lock} locked at bad password #{threshold}", f"LockedOut={states[-1]}")
    record(res["right"] is False, "domain", "locked account refuses the right password (at the PDC)",
           f"ValidateCredentials={res['right']}")
    # 2. Seen from the client's site: br-cl01 authenticates at br-dc01, which learns of the lockout
    #    with the next inter-site replication only (urgent replication is intra-site) - until then
    #    it still accepts the right password (observed). Pull the object to br-dc01 first: repadmin
    #    ON that DC asks its own DSA to replicate (Sync-ADObject, or a push from the PDC, would
    #    authenticate to the other DC as the WinRM user - a double hop that fails).
    client_dc.ps(f"$src = (Get-ADObject (Get-ADDomainController {t['dc']['name']} -Server localhost).NTDSSettingsObjectDN "
                 f"-Properties objectGUID -Server localhost).objectGUID; "
                 f"$dn = (Get-ADUser {lock} -Server localhost).DistinguishedName; "
                 f"repadmin /replsingleobj localhost $src $dn | Out-Null; if ($LASTEXITCODE) {{ throw 'replsingleobj failed' }}")
    seen = client_dc.ps(f"(Get-ADUser {lock} -Properties LockedOut -Server localhost).LockedOut")
    record(seen == "True", "domain", f"lockout replicated to the client's DC ({t['client_dc']['name']})",
           f"LockedOut={seen}")
    share = t["lockout_share"]
    right = client.ps(f"net use {share} /user:{t['domain']}\\{lock} '{user_pw}' 2>&1 | Out-String; "
                      f"net use {share} /delete /y 2>&1 | Out-Null; exit 0")
    record("1909" in right or "locked" in right.lower(), "domain", "locked account refuses the right password (from br-cl01)",
           (right.strip().splitlines() or ["?"])[0][:80])
    dc.ps(f"Unlock-ADAccount -Identity {lock}")

    try:
        run_logons(t, client, user_pw, record, server)
    finally:
        clear_autologon(client)  # never leave a stored password behind, whatever happened

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no",
                       "--", ":/", ":(top,exclude)docs"],  # generated reports do not count
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    with open(report_file, "w") as fh:
        fh.write("# GPO baseline test report\n\n")
        fh.write("Generated by `scripts/gpo-logon-test.sh` from `tests/gpo/logon.yml` on the domain-joined "
                 "Windows 11 client br-cl01 (Branch Users VLAN): computer baseline, domain password and "
                 "lockout policy, and one real interactive logon per user with the drive maps read back.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, value in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {value} |\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
