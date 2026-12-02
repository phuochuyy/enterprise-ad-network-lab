#!/usr/bin/env python3
"""Software deployment test (#40) on the live lab: playbooks/software.yml against br-cl01.

1. Policy: winget is allowed (CIS 18.10.18.1/18.10.18.7, accepted exception) and the other
   App Installer protections are still on.
2. Converge: every package of the catalogue is installed machine-wide, at a version.
3. Idempotent: a second run changes nothing.
4. Drift: a package retired from the catalogue is uninstalled by the next run; put back, the run
   after reinstalls it.
5. Inventory: a program outside the catalogue is flagged unapproved in the report, whether it was
   installed for the machine or by a user for themselves (no admin rights needed), and the flag
   goes when the program goes. Test entries in the Uninstall keys, as an installer writes them:
   in HKLM, and in the hive of a user who is not signed in.
The last run writes docs/clients/software-inventory.md in its normal state.

Usage: software.py <report.md>      (scripts/software-test.sh)
"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tests", "lib"))
from remote import Win  # noqa: E402

HOST = "br-cl01"
RETIRE = "7zip.7zip"
INVENTORY = os.path.join(ROOT, "docs", "clients", "software-inventory.md")
BUILD = os.path.join(ROOT, "ansible", "build", "software", f"{HOST}.json")
POLICY_KEY = r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\AppInstaller"
UNINSTALL = r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
FAKE_KEY, FAKE_NAME, FAKE_USER_NAME = "LabTest-Unapproved", "Lab Test Unapproved Tool", "Lab Test Per-User Tool"
HIVE = "HKU\\LabTestHive"
# CIS 18.10.18.2-6 (Level 1): still disabled. 18.10.18.1 and 18.10.18.7: not configured (the exception).
KEPT_OFF = ["EnableExperimentalFeatures", "EnableHashOverride", "EnableLocalArchiveMalwareScanOverride",
            "EnableBypassCertificatePinningForMicrosoftStore", "EnableMSAppInstallerProtocol"]
ALLOWED = ["EnableAppInstaller", "EnableWindowsPackageManagerCommandLineInterfaces"]


def playbook(extra: dict | None = None) -> tuple[int, int, str, float]:
    """Run playbooks/software.yml: (rc, changed tasks on the client, the client's changes, seconds)."""
    argv = [os.path.join(ROOT, "scripts", "ansible.sh"), "playbooks/software.yml"]
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(extra or {}, fh)
    if extra:
        argv += ["-e", f"@{fh.name}"]
    started = time.time()
    try:
        # One line per result (ansible.cfg prints YAML, which wraps the "Changes" message).
        env = dict(os.environ, ANSIBLE_CALLBACK_RESULT_FORMAT="json")
        r = subprocess.run(argv, capture_output=True, text=True, timeout=3600, env=env)
    finally:
        os.unlink(fh.name)
    recap = re.search(rf"^{HOST}\s+: ok=\d+\s+changed=(\d+)", r.stdout, re.M)
    msg = re.search(r'"msg": "(.*)"', r.stdout)
    if r.returncode:
        print(r.stdout[-3000:], r.stderr[-2000:], flush=True)
    return r.returncode, int(recap.group(1)) if recap else -1, msg.group(1) if msg else "?", time.time() - started


def user_hive(profile: str, body: str) -> str:
    """PowerShell that runs body with $k = the test key in the user's Uninstall key, hive loaded and unloaded."""
    return (f"reg.exe load {HIVE} '{profile}\\NTUSER.DAT' | Out-Null; if ($LASTEXITCODE) {{ throw 'reg load failed' }}; "
            f"try {{ $k = 'Registry::{HIVE}\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{FAKE_KEY}'; {body} }} "
            f"finally {{ [gc]::Collect(); [gc]::WaitForPendingFinalizers(); reg.exe unload {HIVE} | Out-Null }}; exit 0")


def main(report_file: str) -> int:
    client = Win(HOST, "172.17.30.120")
    with open(os.path.join(ROOT, "ansible", "inventory", "group_vars", "workstations.yml")) as fh:
        gv = yaml.safe_load(fh)
    catalog = gv["software_catalog"]
    rows, failures, started = [], 0, time.time()

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    def installed() -> dict:
        out = client.ps(f"Get-ItemProperty '{UNINSTALL}\\*', 'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*' "
                        "-ErrorAction SilentlyContinue | Where-Object DisplayName | "
                        "ForEach-Object { @{ n = $_.DisplayName; v = [string]$_.DisplayVersion } } | ConvertTo-Json -Compress")
        data = json.loads(out) if out else []
        return {d["n"]: d["v"] for d in (data if isinstance(data, list) else [data])}

    def find(apps: dict, display: str) -> str | None:
        hits = [f"{n} {v}".strip() for n, v in apps.items() if re.search(display, n)]
        return ", ".join(hits) if hits else None

    print("--- policy", flush=True)
    client.ps("gpupdate /target:computer /force | Out-Null")
    pol = json.loads(client.ps(f"Get-ItemProperty '{POLICY_KEY}' | Select-Object Enable* | ConvertTo-Json -Compress") or "{}")
    record(all(pol.get(k) == 0 for k in KEPT_OFF), "policy", "App Installer protections still disabled (CIS 18.10.18.2-6)",
           ", ".join(f"{k.removeprefix('Enable')}={pol.get(k, 'unset')}" for k in KEPT_OFF))
    record(not any(k in pol for k in ALLOWED), "policy", "winget and App Installer not disabled (exception 18.10.18.1, 18.10.18.7)",
           ", ".join(f"{k.removeprefix('Enable')}={pol.get(k, 'not configured')}" for k in ALLOWED))

    try:
        print("--- converge", flush=True)
        rc, changed, msg, secs = playbook()
        record(rc == 0, "converge", "playbook run", f"rc={rc}, {changed} changed task(s) in {secs / 60:.0f} min: {msg}")
        apps = installed()
        for p in catalog:
            v = find(apps, p["display"])
            record(v is not None, "converge", f"{p['name']} installed (`{p['id']}`)", v or "missing")
        rc, changed, msg, secs = playbook()
        record(rc == 0 and changed == 0, "converge", "second run changes nothing (idempotent)",
               f"rc={rc}, changed={changed} in {secs:.0f} s: {msg}")

        print(f"--- drift: {RETIRE} retired from the catalogue", flush=True)
        retired = next(p for p in catalog if p["id"] == RETIRE)
        rc, changed, msg, _ = playbook({"software_catalog": [p for p in catalog if p["id"] != RETIRE],
                                        "software_retired": [retired]})
        v = find(installed(), retired["display"])
        record(rc == 0 and f"removed {RETIRE}" in msg and v is None, "drift",
               f"retired {retired['name']} uninstalled by the next run", f"run: {msg}; installed now: {v or 'no'}")
        rc, changed, msg, _ = playbook()
        v = find(installed(), retired["display"])
        record(rc == 0 and f"installed {RETIRE}" in msg and v is not None, "drift",
               f"back in the catalogue: {retired['name']} reinstalled", f"run: {msg}; installed now: {v or 'no'}")

        print("--- inventory", flush=True)
        client.ps(f"New-Item -Path '{UNINSTALL}\\{FAKE_KEY}' -Force | Out-Null; "
                  f"Set-ItemProperty '{UNINSTALL}\\{FAKE_KEY}' -Name DisplayName -Value '{FAKE_NAME}'; "
                  f"Set-ItemProperty '{UNINSTALL}\\{FAKE_KEY}' -Name DisplayVersion -Value '1.0'; "
                  f"Set-ItemProperty '{UNINSTALL}\\{FAKE_KEY}' -Name Publisher -Value 'Unknown'")
        # A user's own install: in the hive of a domain user who is not signed in now.
        profile = client.ps("Get-CimInstance Win32_UserProfile | Where-Object { -not $_.Special -and -not $_.Loaded -and "
                            "$_.SID -like 'S-1-5-21-*' -and $_.LocalPath -notlike '*Administrator*' } | "
                            "Select-Object -First 1 -ExpandProperty LocalPath")
        user = profile.rsplit("\\", 1)[-1]
        client.ps(user_hive(profile, f"New-Item -Path $k -Force | Out-Null; Set-ItemProperty $k -Name DisplayName -Value '{FAKE_USER_NAME}'; "
                                     "Set-ItemProperty $k -Name DisplayVersion -Value '2.0'"))
        rc, *_ = playbook()
        md = open(INVENTORY).read()
        line = next((ln for ln in md.splitlines() if ln.startswith(f"| {HOST} |")), "")
        flags = line.split("|")[-2].strip() if line else "no row"
        record(rc == 0 and FAKE_NAME in flags and "⚠️" in flags, "inventory",
               "an unapproved program installed for the machine is flagged", flags[:120])
        record(f"{FAKE_USER_NAME} (user {user})" in flags, "inventory",
               "an unapproved program a user installed for themselves is flagged (their hive, not signed in)", flags[:120])
    finally:
        client.ps(f"Remove-Item '{UNINSTALL}\\{FAKE_KEY}' -Recurse -ErrorAction SilentlyContinue; exit 0")
        if "profile" in locals() and profile:
            client.ps(user_hive(profile, "Remove-Item $k -Recurse -ErrorAction SilentlyContinue"))

    rc, changed, msg, _ = playbook()  # the report in its normal state
    md = open(INVENTORY).read()
    line = next((ln for ln in md.splitlines() if ln.startswith(f"| {HOST} |")), "")
    inv = json.load(open(BUILD))
    record(rc == 0 and FAKE_NAME not in md and FAKE_USER_NAME not in md and line.rstrip().endswith("| none |"), "inventory",
           "the flag goes when the program is removed", (line.split("|")[-2].strip() if line else "no row"))
    record("❌" not in line and all("✅" in c for c in line.split("|")[4:4 + len(catalog)]), "inventory",
           "report: every catalogue package present with its version", f"{len(inv['software'])} programs on {HOST}, {inv['build']}")

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    with open(report_file, "w") as fh:
        fh.write("# Software deployment test report\n\n")
        fh.write("Generated by `scripts/software-test.sh` (issue #40): `playbooks/software.yml` against the "
                 f"client {HOST}: install, idempotence, drift (a retired package removed, then reinstalled) and "
                 "the inventory's unapproved-software flag. Inventory: [software-inventory.md](software-inventory.md).\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, value in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {' '.join(str(value).replace('|', '/').split()) or '-'} |\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
