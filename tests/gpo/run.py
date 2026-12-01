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


def run_logons(t: dict, client: "Host", user_pw: str, record) -> None:
    for logon in t["logons"]:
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
        run_logons(t, client, user_pw, record)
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
