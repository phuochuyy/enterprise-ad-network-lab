#!/usr/bin/env python3
"""Joiner/leaver test (#44) on the live lab: the onboarding and offboarding scripts, end to end.

1. Dry run: Onboard-User.ps1 -WhatIf creates nothing.
2. Joiner: a Branch salesperson with a Vietnamese name. The account lands in the right OU with
   exactly the groups of the role and site, a password that must be changed, and the ticket.
   A privileged role without an approver is refused.
3. First logon: the initial password alone does not let the user in. The user changes it from
   the workstation (the same API as the Ctrl+Alt+Del "change password" screen), then one real
   interactive logon on br-cl01 gets the drives and the printer from the groups. These are the
   checks of the GPO logon test (tests/gpo/run.py, check_logon).
4. Leaver: Offboard-User.ps1 -WhatIf changes nothing; the real run disables the account, records
   and removes the groups, and moves it to the Leavers OU. The user can then no longer log on.
   Running it twice, or on a Tier 0 account, is refused.
The test user is deleted at the start and at the end, so the test can run again.

Usage: joiner_leaver.py <report.md>      (scripts/joiner-leaver-test.sh)
"""
import base64
import datetime
import importlib.util
import json
import os
import re
import secrets as pysecrets
import string
import subprocess
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "tests", "lib"))
from remote import Win, secrets  # noqa: E402

spec = importlib.util.spec_from_file_location("gpo_run", os.path.join(ROOT, "tests", "gpo", "run.py"))
gpo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpo)

REMOTE_DIR = r"C:\ProgramData\LabTest\identity"
FILES = ["Onboard-User.ps1", "Offboard-User.ps1", "job-roles.json"]
DOMAIN, DOMAIN_DN = "corp.huylab.internal", "DC=corp,DC=huylab,DC=internal"
PDC = "hq-dc01.corp.huylab.internal"
JOINER = {"given": "Thị Bình", "surname": "Trần", "site": "Branch", "role": "Sales", "ticket": "HR-1042",
          "user": "binh.tran", "ou": "OU=Users,OU=Branch,OU=CORP", "groups": ["G-Sales", "G-Staff-Branch"],
          "drives": {"P": "Public", "S": "Sales"}, "printers": ["BR-PRN01"], "default": "BR-PRN01",
          "denied": "HQ-PRN01"}
LEAVER_TICKET = "HR-1077"

# The Ctrl+Alt+Del "change password" call: the user's old and new password, no session of theirs.
# Winlogon makes it as SYSTEM, that is with the computer's domain account; from a WinRM session
# (a network logon that cannot authenticate onward) it fails with 1351, measured. So the test runs
# it the way Windows does: in a one-off SYSTEM task on the workstation.
CHANGE_PW = (
    "Add-Type -Namespace Lab -Name Net -MemberDefinition '[DllImport(\"netapi32.dll\", CharSet=CharSet.Unicode)] "
    "public static extern int NetUserChangePassword(string d, string u, string o, string n);'; "
)


def as_system(client, body: str, timeout: int = 120) -> str:
    """Run PowerShell as SYSTEM on the client; its last output line. The task is removed after."""
    out = r"C:\ProgramData\LabTest\system.txt"
    enc = base64.b64encode(f"$r = & {{ {body} }}; Set-Content -Path '{out}' -Value $r".encode("utf-16-le")).decode()
    client.ps(f"New-Item -ItemType Directory -Force C:\\ProgramData\\LabTest | Out-Null; if (Test-Path '{out}') {{ Remove-Item '{out}' }}; "
              f"$a = New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -EncodedCommand {enc}'; "
              "$p = New-ScheduledTaskPrincipal -UserId SYSTEM -LogonType ServiceAccount; "
              "Register-ScheduledTask -TaskName LabSystem -Action $a -Principal $p -Force | Out-Null; Start-ScheduledTask LabSystem")
    try:
        deadline, text = time.time() + timeout, ""
        while not text and time.time() < deadline:
            time.sleep(3)
            text = client.ps(f"if (Test-Path '{out}') {{ Get-Content '{out}' }}")
        return text.strip()
    finally:
        client.ps(f"Unregister-ScheduledTask -TaskName LabSystem -Confirm:$false -ErrorAction SilentlyContinue; "
                  f"if (Test-Path '{out}') {{ Remove-Item '{out}' }}; exit 0")


def password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(pysecrets.choice(alphabet) for _ in range(20)) + "a1!A"


def main(report_file: str) -> int:
    sec = secrets()
    dc, br_dc = Win("hq-dc01", "172.16.20.11"), Win("br-dc01", "172.17.20.11")
    with open(os.path.join(ROOT, "tests", "gpo", "logon.yml")) as fh:
        t = yaml.safe_load(fh)
    client = gpo.Host(t["client"]["ip"], sec["admin_password"])
    server = gpo.Host(t["print_server"]["ip"], sec["admin_password"])
    user = JOINER["user"]
    rows, failures, started = [], 0, time.time()

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    def script(name: str, args: str) -> dict:
        """Run one of the scripts on the PDC; its output object (or its error) as a dict."""
        out = dc.ps(f"try {{ $r = & '{REMOTE_DIR}\\{name}' {args}; "
                    "$r | Select-Object * -ExcludeProperty InitialPassword | ConvertTo-Json -Compress } "
                    "catch { @{ error = $_.Exception.Message } | ConvertTo-Json -Compress }")
        return json.loads(out.splitlines()[-1]) if out else {}

    def state() -> dict:
        out = dc.ps(f"$u = Get-ADUser -Filter \"sAMAccountName -eq '{user}'\" -Properties MemberOf, Description, info, "
                    "pwdLastSet, Department, DisplayName, Enabled; if ($u) { @{ dn = $u.DistinguishedName; "
                    "enabled = $u.Enabled; groups = @($u.MemberOf | ForEach-Object { (Get-ADGroup $_).Name } | Sort-Object); "
                    "description = $u.Description; info = $u.info; pwdLastSet = [string]$u.pwdLastSet; "
                    "department = $u.Department; "
                    # WinRM's stdout is in the OEM code page: Vietnamese marks would come back as "?".
                    "display = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($u.DisplayName)) } "
                    "| ConvertTo-Json -Compress }")
        if not out:
            return {}
        st = json.loads(out)
        st["display"] = base64.b64decode(st["display"]).decode() if st.get("display") else ""
        return st

    def to_branch() -> None:
        # br-cl01 authenticates at br-dc01: pull the domain partition there now, not at the next
        # inter-site replication (repadmin ON br-dc01, so no credentials are delegated).
        br_dc.ps(f"repadmin /replicate localhost {PDC} {DOMAIN_DN} | Out-Null; exit 0")

    def validate(pw: str) -> str:
        return dc.ps("Add-Type -AssemblyName System.DirectoryServices.AccountManagement; "
                     f"(New-Object System.DirectoryServices.AccountManagement.PrincipalContext('Domain', '{PDC}'))"
                     f".ValidateCredentials('{user}', '{pw}', [System.DirectoryServices.AccountManagement.ContextOptions]::Negotiate)")

    def cleanup() -> None:
        dc.ps(f"Get-ADUser -Filter \"sAMAccountName -like '{user}*'\" | Remove-ADUser -Confirm:$false; exit 0")
        client.ps(f"Get-CimInstance Win32_UserProfile | Where-Object LocalPath -like '*\\{user}*' | "
                  "Remove-CimInstance -ErrorAction SilentlyContinue; exit 0")
        to_branch()

    print("--- setup: the scripts on the PDC, no earlier test user", flush=True)
    dc.ps(f"New-Item -ItemType Directory -Force '{REMOTE_DIR}' | Out-Null")
    for f in FILES:
        data = base64.b64encode(open(os.path.join(ROOT, "scripts", "identity", f), "rb").read()).decode()
        dc.ps(f"Remove-Item '{REMOTE_DIR}\\{f}' -ErrorAction SilentlyContinue; exit 0")
        for i in range(0, len(data), 1500):  # a WinRM command line holds about 8 KB
            dc.ps(f"$b = [Convert]::FromBase64String('{data[i:i + 1500]}'); "
                  f"$s = [IO.File]::Open('{REMOTE_DIR}\\{f}', 'Append'); $s.Write($b, 0, $b.Length); $s.Close()")
    cleanup()
    record(not state(), "setup", f"no account {user} before the test", "absent")

    onboard = (f"-GivenName '{JOINER['given']}' -Surname '{JOINER['surname']}' -Site {JOINER['site']} "
               f"-JobRole {JOINER['role']} -Ticket {JOINER['ticket']}")
    try:
        print("--- joiner", flush=True)
        r = script("Onboard-User.ps1", onboard + " -WhatIf")
        record(r.get("SamAccountName") == user and r.get("WhatIf") is True and not state(), "joiner",
               "dry run (-WhatIf) names the account and creates nothing",
               f"would create {r.get('UserPrincipalName', r.get('error'))}; account exists: {bool(state())}")
        r = script("Onboard-User.ps1", "-GivenName 'An' -Surname 'Le' -Site HQ -JobRole IT -Ticket HR-1 -WhatIf")
        record("ApprovedBy" in r.get("error", ""), "joiner", "a privileged role (IT) without -ApprovedBy is refused",
               (r.get("error") or "NOT refused")[:100])

        initial, new = password(), password()
        r = script("Onboard-User.ps1", onboard + f" -InitialPassword (ConvertTo-SecureString '{initial}' -AsPlainText -Force)")
        s = state()
        record(r.get("SamAccountName") == user and s.get("dn") == f"CN={user},{JOINER['ou']},{DOMAIN_DN}", "joiner",
               f"account {user} created in {JOINER['ou']} (Vietnamese name folded to ASCII)", s.get("dn") or str(r))
        record(s.get("display") == f"{JOINER['given']} {JOINER['surname']}", "joiner",
               "display name keeps the Vietnamese marks", s.get("display") or "?")
        record(s.get("groups") == sorted(JOINER["groups"]), "joiner", f"groups exactly {', '.join(JOINER['groups'])}",
               ", ".join(s.get("groups", [])) or "none")
        record(s.get("enabled") is True and s.get("pwdLastSet") == "0", "joiner",
               "enabled, password must be changed at first logon", f"enabled={s.get('enabled')} pwdLastSet={s.get('pwdLastSet')}")
        record(JOINER["ticket"] in (s.get("description") or "") and s.get("department") == "Sales", "joiner",
               "ticket in the description, department from the role", f"{s.get('description')}; {s.get('department')}")

        print("--- first logon", flush=True)
        to_branch()
        v = validate(initial)
        record(v == "False", "first logon", "the initial password alone does not log on (must change first)",
               f"ValidateCredentials={v}")
        rc = as_system(client, CHANGE_PW + f"[Lab.Net]::NetUserChangePassword('{PDC}', '{user}', '{initial}', '{new}')")
        record(rc == "0", "first logon", "the user changes the password at br-cl01 (the Ctrl+Alt+Del API, as Winlogon)",
               f"NetUserChangePassword={rc or 'no result'}")
        to_branch()
        logon = {"user": user, "drives": JOINER["drives"], "printers": JOINER["printers"],
                 "default": JOINER["default"], "denied": JOINER["denied"]}
        try:
            gpo.check_logon(t, client, server, logon, new, record)
        finally:
            gpo.clear_autologon(client)

        print("--- leaver", flush=True)
        before = state()
        r = script("Offboard-User.ps1", f"-Identity {user} -Ticket {LEAVER_TICKET} -WhatIf")
        record(r.get("WhatIf") is True and state() == before, "leaver", "dry run (-WhatIf) changes nothing",
               f"would remove {', '.join(r.get('RemovedGroups') or [])}; account unchanged: {state() == before}")
        r = script("Offboard-User.ps1", f"-Identity {user} -Ticket {LEAVER_TICKET}")
        s = state()
        record(s.get("enabled") is False, "leaver", "account disabled", f"enabled={s.get('enabled')}")
        record(s.get("dn") == f"CN={user},OU=Leavers,OU=CORP,{DOMAIN_DN}", "leaver", "moved to OU=Leavers", s.get("dn") or "?")
        record(not s.get("groups"), "leaver", "every group removed (Domain Users stays, as primary group)",
               ", ".join(s.get("groups") or []) or "none")
        record(all(g in (s.get("info") or "") for g in JOINER["groups"]) and LEAVER_TICKET in (s.get("description") or ""),
               "leaver", "former groups recorded in the notes, ticket in the description",
               f"{s.get('description')}; {(s.get('info') or '')[:90]}")
        to_branch()
        v = validate(new)
        record(v == "False", "leaver", "the user's own password no longer works (at the PDC)", f"ValidateCredentials={v}")
        out = client.ps(f"net use \\\\hq-fs01.{DOMAIN}\\IPC$ /user:CORP\\{user} '{new}' 2>&1 | Out-String; "
                        f"net use \\\\hq-fs01.{DOMAIN}\\IPC$ /delete /y 2>&1 | Out-Null; exit 0")
        record("1331" in out or "disabled" in out.lower(), "leaver", "logon refused from br-cl01: account disabled",
               (out.strip().splitlines() or ["?"])[0][:90])
        r = script("Offboard-User.ps1", f"-Identity {user} -Ticket {LEAVER_TICKET} -WhatIf")
        record("already" in r.get("error", ""), "leaver", "offboarding twice is refused", (r.get("error") or "NOT refused")[:90])
        r = script("Offboard-User.ps1", f"-Identity Administrator -Ticket {LEAVER_TICKET} -WhatIf")
        record("Tier 0" in r.get("error", ""), "leaver", "a Tier 0 account is refused (its own process)",
               (r.get("error") or "NOT refused")[:90])
    finally:
        print("--- cleanup", flush=True)
        cleanup()
        dc.ps(f"Remove-Item '{REMOTE_DIR}' -Recurse -Force -ErrorAction SilentlyContinue; exit 0")

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no",
                       "--", ":/", ":(top,exclude)docs"], capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    with open(report_file, "w") as fh:
        fh.write("# Joiner and leaver test report\n\n")
        fh.write("Generated by `scripts/joiner-leaver-test.sh` (issue #44): `scripts/identity/Onboard-User.ps1` and "
                 "`Offboard-User.ps1` run on the live lab, with a real first logon of the new user on br-cl01 "
                 "(Branch) and the leaver's logon refused afterwards. SOPs: "
                 "[onboarding](onboarding.md), [offboarding](offboarding.md).\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, value in rows:
            cell = " ".join(str(value).replace("|", "/").split()) or "-"
            cell = re.sub(r"(\S+@\S+)", r"`\1`", cell)  # a UPN is not a link (markdownlint MD034)
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {cell} |\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
