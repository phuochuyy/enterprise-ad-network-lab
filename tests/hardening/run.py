#!/usr/bin/env python3
"""AD hardening test (issue #33): proves each control of playbooks/hardening.yml on the live lab.

1. Recycle Bin: a user with a group membership is deleted, then restored from the Recycle Bin
   with the same SID, attributes and membership.
2. Tier 0: the named admin is a Domain Admin and in Protected Users through the Tier 0 group;
   the Tier 0 PSO is its resultant policy and refuses a password shorter than its minimum;
   NTLM is refused for it (Protected Users) while Kerberos logon works on a DC; on every
   lower-tier host each logon type is refused with ERROR_LOGON_TYPE_NOT_GRANTED (1385), while a
   normal user can still log on there (control), and the refusal is in the Security log (4625).
3. Windows LAPS: each member's local Administrator password is in AD, encrypted, decryptable by
   the readers group only; a rotation changes it, the new one is valid for the local
   Administrator and the old one is not; the delegated reader gets it, a normal user does not.
   Each DC's DSRM password is managed too, decryptable by Domain Admins only.
4. Every Windows host sits on the DomainAuthenticated network profile (Domain firewall profile).
   Audit: every Windows host runs exactly the configured advanced audit subcategories, with
   legacy category policy forced off and a large Security log; account changes are audited.

Logons are tested with LogonUser on the host itself (no session is left behind). Everything runs
over WinRM (HTTPS, NTLM) as the domain Administrator - the documented automation exception.

Usage: run.py <hosts.yml> <group_vars/domain_controllers.yml> <report.md>
"""
import base64
import datetime
import json
import os
import subprocess
import sys
import time

import winrm
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from lib.remote import Win, secrets  # noqa: E402

LOGON_TYPES = {2: "interactive", 3: "network", 4: "batch", 5: "service"}
# LogonUser from PowerShell: 0 = success, otherwise the Win32 error (1385 logon type not granted,
# 1326 bad user name or password).
LOGON_PS = r"""
if (-not ('Lab.Logon' -as [type])) {
Add-Type -Namespace Lab -Name Logon -MemberDefinition @'
[DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
public static extern bool LogonUser(string user, string domain, string password, int type, int provider, out IntPtr token);
[DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr handle);
'@
}
function Test-Logon([string]$User, [string]$Domain, [string]$Password, [int]$Type) {
    $h = [IntPtr]::Zero
    $ok = [Lab.Logon]::LogonUser($User, $Domain, $Password, $Type, 0, [ref]$h)
    $err = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
    if ($ok) { [void][Lab.Logon]::CloseHandle($h); 0 } else { $err }
}
"""


def psq(text: str) -> str:
    """A PowerShell expression for any string: LAPS passwords may hold quotes or $."""
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{base64.b64encode(text.encode()).decode()}')))"


def ntlm_logon(ip: str, user: str, password: str) -> str:
    """WinRM with NTLM as the given account: 'ok' or the rejection."""
    s = winrm.Session(f"https://{ip}:5986/wsman", auth=(user, password), transport="ntlm",
                      server_cert_validation="ignore", operation_timeout_sec=60, read_timeout_sec=90)
    try:
        r = s.run_ps("'ok'")
        return "ok" if r.status_code == 0 else f"exit {r.status_code}"
    except Exception as e:  # noqa: BLE001 - the rejection IS the result
        return str(e).splitlines()[0][:90]


def main(hosts_file: str, vars_file: str, report_file: str) -> int:
    with open(hosts_file) as fh:
        t = yaml.safe_load(fh)
    with open(vars_file) as fh:
        v = yaml.safe_load(fh)
    sec = secrets()
    dom, t0 = t["domain"], v["ad_tier0"]
    t0_user, t0_pw, user_pw = t0["admins"][0]["name"], sec["ad_tier0_password"], sec["ad_test_user_password"]
    dc = Win(t["dc"]["name"], t["dc"]["ip"])
    members = [Win(m["name"], m["ip"]) for m in t["members"]]
    dcs = {t["dc"]["name"]: dc} | {d["name"]: Win(d["name"], d["ip"]) for d in t["other_dcs"]}
    site_dc = {m["name"]: dcs[m["site_dc"]] for m in t["members"]}
    all_hosts = list(dcs.values()) + members
    rows, failures = [], 0
    started = time.time()
    since = dc.ps("(Get-Date).ToUniversalTime().ToString('o')")

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    # 1. Recycle Bin ------------------------------------------------------------------------------
    print("--- Recycle Bin", flush=True)
    rb = t["recycle_user"]
    on = dc.ps("(Get-ADOptionalFeature 'Recycle Bin Feature').EnabledScopes.Count")
    record(int(on) > 0, "recycle bin", "Recycle Bin feature enabled", f"enabled scopes: {on}")
    res = json.loads(dc.ps(f"""
        $ErrorActionPreference = 'Stop'
        $dn = '{rb['ou']},' + (Get-ADDomain).DistinguishedName
        Get-ADUser -Filter "SamAccountName -eq '{rb['name']}'" | Remove-ADUser -Confirm:$false
        New-ADUser -Name {rb['name']} -SamAccountName {rb['name']} -Path $dn -Description 'recycle bin test' `
            -AccountPassword (ConvertTo-SecureString '{user_pw}' -AsPlainText -Force) -Enabled $true
        Add-ADGroupMember -Identity {rb['group']} -Members {rb['name']}
        $before = Get-ADUser {rb['name']} -Properties Description, MemberOf
        Remove-ADUser -Identity $before -Confirm:$false
        $gone = -not (Get-ADUser -Filter "SamAccountName -eq '{rb['name']}'")
        $deleted = Get-ADObject -IncludeDeletedObjects -Filter "objectSid -eq '$($before.SID)' -and isDeleted -eq `$true"
        $sw = [Diagnostics.Stopwatch]::StartNew()
        Restore-ADObject -Identity $deleted
        $after = Get-ADUser {rb['name']} -Properties Description, MemberOf
        $sw.Stop()
        Remove-ADUser -Identity $after -Confirm:$false   # leave nothing behind (it stays in the bin)
        @{{ gone = $gone; inBin = [bool]$deleted; sameSid = $after.SID.Value -eq $before.SID.Value;
           sid = $after.SID.Value; desc = $after.Description; dn = $after.DistinguishedName -eq $before.DistinguishedName;
           groups = @($after.MemberOf | ForEach-Object {{ ($_ -split ',')[0] -replace '^CN=' }}); ms = $sw.ElapsedMilliseconds }} |
            ConvertTo-Json -Compress"""))
    record(res["gone"] and res["inBin"], "recycle bin", f"deleted {rb['name']} is gone and in the Recycle Bin",
           f"gone={res['gone']} inBin={res['inBin']}")
    record(res["sameSid"] and res["dn"], "recycle bin", "restored with the same SID, in the same OU", res["sid"])
    record(res["desc"] == "recycle bin test" and rb["group"] in res["groups"], "recycle bin",
           f"attributes and the {rb['group']} membership come back", f"description='{res['desc']}' memberOf={res['groups']}")
    record(True, "recycle bin", "restore time", f"{res['ms']} ms")

    # 2. Tier 0 -----------------------------------------------------------------------------------
    print("--- Tier 0", flush=True)
    res = json.loads(dc.ps(f"""
        $u = Get-ADUser {t0_user} -Properties CanonicalName
        $groups = @(Get-ADGroup -LDAPFilter "(member:1.2.840.113556.1.4.1941:=$($u.DistinguishedName))" | ForEach-Object Name)
        $pso = Get-ADUserResultantPasswordPolicy -Identity {t0_user}
        $ctl = Get-ADUserResultantPasswordPolicy -Identity {t['control_user']}
        @{{ ou = $u.CanonicalName; groups = $groups; pso = $pso.Name; min = $pso.MinPasswordLength; ctl = [string]$ctl.Name }} |
            ConvertTo-Json -Compress"""))
    record("/CORP/Admin/" in res["ou"], "tier 0", f"{t0_user} lives in OU=Admin", res["ou"])
    for g in ["Domain Admins", "Protected Users", t0["group"]]:
        record(g in res["groups"], "tier 0", f"{t0_user} is (nested) in {g}", ", ".join(sorted(res["groups"])))
    pso = v["ad_tier0_pso"]
    record(res["pso"] == pso["name"] and int(res["min"]) == pso["min_length"], "tier 0",
           f"resultant password policy is {pso['name']} (min {pso['min_length']})", f"{res['pso']} min {res['min']}")
    record(res["ctl"] == "", "tier 0", f"{t['control_user']} keeps the domain policy (no PSO)", res["ctl"] or "domain policy")
    short = "Aa1-" + "x" * (pso["min_length"] - 5)  # complex, one character below the PSO minimum
    out = dc.ps(f"try {{ Set-ADAccountPassword {t0_user} -Reset -NewPassword (ConvertTo-SecureString '{short}' "
                f"-AsPlainText -Force); 'accepted' }} catch {{ $_.Exception.Message }}")
    record(out != "accepted", "tier 0", f"a {len(short)}-character password is refused for {t0_user}", out[:90])

    ntlm = ntlm_logon(t["dc"]["ip"], f"{dom}\\{t0_user}", t0_pw)
    record(ntlm != "ok", "tier 0", f"NTLM refused for {t0_user} (Protected Users) - WinRM to {dc.name}", ntlm)
    kerb = dc.ps(LOGON_PS + f"Test-Logon '{t0_user}' '{dom}' '{t0_pw}' 2")
    record(kerb == "0", "tier 0", f"{t0_user} logs on to a DC (Kerberos, Tier 0 host)", f"LogonUser interactive = {kerb}")

    for m in members:
        codes = json.loads(m.ps(LOGON_PS + "@(" + ", ".join(
            f"(Test-Logon '{t0_user}' '{dom}' '{t0_pw}' {lt})" for lt in LOGON_TYPES) + ") | ConvertTo-Json -Compress"))
        for (lt, name), code in zip(LOGON_TYPES.items(), codes):
            record(code == 1385, "tier 0", f"{t0_user} {name} logon refused on {m.name}",
                   f"error {code}" + (" (logon type not granted)" if code == 1385 else ""))
        lt = next(mm["control_logon"] for mm in t["members"] if mm["name"] == m.name)
        ctl = m.ps(LOGON_PS + f"Test-Logon '{t['control_user']}' '{dom}' '{user_pw}' {lt}")
        record(ctl == "0", "tier 0", f"control: {t['control_user']} {LOGON_TYPES[lt]} logon works on {m.name}", f"LogonUser = {ctl}")
        rights = m.ps("$f = \"$env:TEMP\\hardening-test-rights.inf\"; secedit /export /areas USER_RIGHTS /cfg $f | Out-Null; "
                      "$sid = (New-Object Security.Principal.NTAccount('" + dom + "', '" + t0["group"] + "'))"
                      ".Translate([Security.Principal.SecurityIdentifier]).Value; "
                      "$r = @(Get-Content $f | Where-Object { $_ -match '^SeDeny' -and $_ -match $sid } | "
                      "ForEach-Object { ($_ -split ' = ')[0] }); Remove-Item $f; $r -join ','")
        want = set(t0["deny_rights"])
        record(want <= set(rights.split(",")), "tier 0", f"all {len(want)} deny rights in effect on {m.name} (incl. RDP)",
               rights)
        ev = m.ps(f"@(Get-WinEvent -FilterHashtable @{{LogName='Security'; Id=4625; StartTime=[datetime]'{since}'}} "
                  f"-ErrorAction SilentlyContinue | Where-Object {{ $_.Properties[5].Value -eq '{t0_user}' -and "
                  f"('{{0:X8}}' -f $_.Properties[7].Value) -eq 'C000015B' }}).Count")
        record(int(ev) >= len(LOGON_TYPES), "tier 0", f"refusals audited on {m.name} (4625, 0xC000015B)", f"{ev} events")

    # 3. Windows LAPS -----------------------------------------------------------------------------
    print("--- Windows LAPS", flush=True)
    laps = v["laps"]
    reader = f"{dom}\\{laps['readers']}"
    for m in members:
        sdc = site_dc[m.name]
        cur = json.loads(sdc.ps(f"Get-LapsADPassword -Identity {m.name} -AsPlainText | Select-Object Account, "
                                f"@{{n='Source';e={{\"$($_.Source)\"}}}}, AuthorizedDecryptor, "
                               f"@{{n='Pw';e={{$_.Password}}}}, @{{n='Upd';e={{$_.PasswordUpdateTime.ToString('o')}}}} | "
                               f"ConvertTo-Json -Compress") or "null")
        if not cur:
            record(False, "laps", f"{m.name}: password in AD", "none - LAPS policy not processed")
            continue
        rid500 = m.ps("(Get-LocalUser | Where-Object { $_.SID.Value -like '*-500' }).Name")
        record(cur["Source"] == "EncryptedPassword" and cur["Account"] == rid500, "laps",
               f"{m.name}: built-in Administrator (RID 500) password in AD, encrypted",
               f"{cur['Source']}, account {cur['Account']} (RID 500: {rid500})")
        record(cur["AuthorizedDecryptor"] == reader, "laps", f"{m.name}: only {reader} may decrypt",
               f"AuthorizedDecryptor {cur['AuthorizedDecryptor']}")
        old_pw = cur["Pw"]
        m.ps("Reset-LapsPassword")
        new = json.loads(sdc.ps(f"Get-LapsADPassword -Identity {m.name} -AsPlainText | Select-Object "
                               f"@{{n='Pw';e={{$_.Password}}}}, @{{n='Upd';e={{$_.PasswordUpdateTime.ToString('o')}}}} | "
                               f"ConvertTo-Json -Compress"))
        record(new["Pw"] != old_pw and new["Upd"] > cur["Upd"], "laps", f"{m.name}: rotation writes a new password",
               f"updated {cur['Upd'][:19]} -> {new['Upd'][:19]}")
        # Interactive: CIS denies local accounts the network logon on the lower tiers. The account
        # is the one LAPS reports (RID 500, renamed by the CIS GPO).
        acct = cur["Account"]
        codes = json.loads(m.ps(LOGON_PS + f"@((Test-Logon '{acct}' '.' {psq(new['Pw'])} 2), "
                                f"(Test-Logon '{acct}' '.' {psq(old_pw)} 2)) | ConvertTo-Json -Compress"))
        record(codes[0] == 0, "laps", f"{m.name}: new password valid for {acct}", f"LogonUser interactive = {codes[0]}")
        record(codes[1] == 1326, "laps", f"{m.name}: previous password no longer valid", f"LogonUser interactive = {codes[1]}")
        for who, should in ((t["laps_reader"], True), (t["laps_non_reader"], False)):
            got = sdc.ps(f"$c = New-Object PSCredential('{dom}\\{who}', (ConvertTo-SecureString '{user_pw}' -AsPlainText -Force)); "
                        f"try {{ $r = Get-LapsADPassword -Identity {m.name} -AsPlainText -Credential $c -DomainController "
                        f"{sdc.name} -ErrorAction Stop; if ($r.Password) {{ if ($r.Password -eq {psq(new['Pw'])}) "
                        f"{{ 'read: matches' }} else {{ 'read: differs' }} }} else {{ \"no password ($($r.DecryptionStatus))\" }} }} "
                        f"catch {{ 'refused: ' + $_.Exception.Message }}")
            ok = got == "read: matches" if should else not got.startswith("read")
            record(ok, "laps", f"{m.name}: {who} {'can' if should else 'cannot'} read the password", got[:90])
    # Domain controllers: LAPS manages the DSRM password; only Tier 0 (Domain Admins) decrypts it.
    for name, d in dcs.items():
        cur = json.loads(d.ps(f"Get-LapsADPassword -Identity {name} -AsPlainText | Select-Object "
                              f"@{{n='Source';e={{\"$($_.Source)\"}}}}, AuthorizedDecryptor, "
                              f"@{{n='Has';e={{[bool]$_.Password}}}} | ConvertTo-Json -Compress") or "null")
        record(bool(cur) and cur["Source"] == "EncryptedDSRMPassword" and cur["Has"], "laps",
               f"{name}: DSRM password managed by LAPS, encrypted", f"{cur and cur['Source']}")
        record(bool(cur) and cur["AuthorizedDecryptor"] == v["laps"]["dc_decryptor"], "laps",
               f"{name}: only {v['laps']['dc_decryptor']} may decrypt it", f"AuthorizedDecryptor {cur and cur['AuthorizedDecryptor']}")
        got = d.ps(f"$c = New-Object PSCredential('{dom}\\{t['laps_reader']}', (ConvertTo-SecureString '{user_pw}' -AsPlainText -Force)); "
                   f"try {{ $r = Get-LapsADPassword -Identity {name} -AsPlainText -Credential $c -DomainController {name} -ErrorAction Stop; "
                   f"if ($r.Password) {{ 'read' }} else {{ 'no password' }} }} catch {{ 'refused: ' + $_.Exception.Message }}")
        record(not got.startswith("read"), "laps", f"{name}: {t['laps_reader']} (Tier 1 LAPS reader) cannot read the DSRM password",
               got[:90])

    # 4. Advanced audit ---------------------------------------------------------------------------
    print("--- audit policy", flush=True)
    label = {1: "Success", 2: "Failure", 3: "Success and Failure"}
    want = {s["name"]: label[s["value"]] for s in v["gpo_audit"]["subcategories"]}
    for h in all_hosts:
        cat = h.ps("(Get-NetConnectionProfile | ForEach-Object NetworkCategory) -join ','")
        record(cat == "DomainAuthenticated", "firewall", f"{h.name}: network profile DomainAuthenticated (Domain firewall profile in force)",
               cat)
        got = json.loads(h.ps("$m = @{}; auditpol /get /category:* /r | ConvertFrom-Csv | ForEach-Object { "
                              "$m[$_.Subcategory.Trim()] = $_.'Inclusion Setting' }; $m | ConvertTo-Json -Compress"))
        bad = [f"{k}: {got.get(k)}" for k, w in want.items() if got.get(k) != w]
        record(not bad, "audit", f"{h.name}: {len(want)} subcategories as configured", "; ".join(bad)[:120] or "all match")
        # The size the policy sets (the channel API keeps reporting its own configured size).
        reg = json.loads(h.ps("@{ force = (Get-ItemProperty HKLM:\\System\\CurrentControlSet\\Control\\Lsa).SCENoApplyLegacyAuditPolicy; "
                              "size = (Get-ItemProperty HKLM:\\Software\\Policies\\Microsoft\\Windows\\EventLog\\Security "
                              "-ErrorAction SilentlyContinue).MaxSize } | ConvertTo-Json -Compress"))
        record(reg["force"] == 1 and (reg["size"] or 0) >= v["gpo_audit"]["security_log_max_kb"], "audit",
               f"{h.name}: subcategory settings forced, Security log policy >= {v['gpo_audit']['security_log_max_kb']} KB",
               f"SCENoApplyLegacyAuditPolicy={reg['force']}, MaxSize policy {reg['size']} KB")
    ev = json.loads(dc.ps(f"$e = Get-WinEvent -FilterHashtable @{{LogName='Security'; Id=4720,4726; StartTime=[datetime]'{since}'}} "
                          f"-ErrorAction SilentlyContinue | Where-Object {{ $_.Properties[0].Value -eq '{rb['name']}' }}; "
                          f"@{{ created = @($e | Where-Object Id -eq 4720).Count; deleted = @($e | Where-Object Id -eq 4726).Count }} | "
                          f"ConvertTo-Json -Compress"))
    record(ev["created"] >= 1 and ev["deleted"] >= 2, "audit", f"{rb['name']} creation (4720) and deletions (4726) audited on {dc.name}",
           f"4720 x{ev['created']}, 4726 x{ev['deleted']}")

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    with open(report_file, "w") as fh:
        fh.write("# AD hardening test report\n\n")
        fh.write("Generated by `scripts/hardening-test.sh` (`tests/hardening/run.py`) against the live lab: "
                 "Recycle Bin, Tier 0 model with Protected Users and its password policy, Windows LAPS and the "
                 "advanced audit policy (issue #33). Expected values come from `group_vars/domain_controllers.yml`.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, value in rows:
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {str(value).replace('|', '/')} |\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
