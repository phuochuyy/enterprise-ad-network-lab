#!/usr/bin/env python3
"""Linux domain join test (tests/linux/join.yml) against hq-lnx01, which already exists.

1. The join: realm configured as a Kerberos member with group-based logon, the computer account
   in its OU with its host SPN, the machine keytab accepted by the KDC, the address registered
   in AD DNS by sssd, the clock synchronised from a DC.
2. Real SSH logons of domain users with their AD password (no keys), per user:
   - logon allowed or refused - a refusal must be sssd's access control (pam_sss account phase,
     read from the journal), never a wrong password or a network error;
   - sudo allowed or refused by AD group (with the user's password);
   - Kerberos SSO: the password logon yields a TGT, which then logs on to hq-lnx01 again over SSH
     with GSSAPI only and opens an SMB share on the Windows file server - no password either time.
Writes a Markdown report.

Usage: run.py <join.yml> <report.md>      (scripts/linux-join-test.sh)
"""
import datetime
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time

import winrm
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
SECRETS = os.path.expanduser("~/.config/lab/secrets.json")
KEY = os.path.expanduser("~/.config/lab/id_ed25519")
SSH = ["ssh", "-o", "StrictHostKeyChecking=accept-new", "-o",
       f"UserKnownHostsFile={os.path.expanduser('~/.config/lab/known_hosts')}",
       "-o", "ConnectTimeout=15", "-o", "ControlMaster=no", "-o", "LogLevel=ERROR"]

# Runs as the domain user after the password logon; the first line of stdin is the password.
USER_SCRIPT = r"""
read -r PW
echo "user=$(id -un)"
echo "home=$([ -d "$HOME" ] && echo "$HOME")"
echo "principal=$(klist 2>/dev/null | sed -n 's/^Default principal: //p')"
echo "tgt=$(klist 2>/dev/null | awk '/krbtgt\//{print $NF; exit}')"
echo "sudo=$(printf '%s\n' "$PW" | sudo -S -k -p '' id -u 2>&1 | tr '\n' ' ')"
echo "gssapi_ssh=$(ssh -o BatchMode=yes -o GSSAPIAuthentication=yes -o PreferredAuthentications=gssapi-with-mic \
  -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR {fqdn} id -un 2>&1 | tr '\n' ' ')"
echo "smb=$(smbclient //{fs}/{share} --use-kerberos=required -c ls 2>&1 | grep -oE 'NT_STATUS_[A-Z_]+|blocks of size' | head -1)"
"""


def ssh_key(ip: str, command: str) -> tuple[int, str]:
    """As the automation user (key, sudo)."""
    r = subprocess.run([*SSH, "-i", KEY, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", f"ansible@{ip}", command],
                       capture_output=True, text=True, timeout=300)
    return r.returncode, (r.stdout + r.stderr).strip()


def ssh_password(ip: str, user: str, password: str, script: str, askpass: str) -> tuple[int, str]:
    """As a domain user with the AD password only: no key, no agent, no Kerberos from here."""
    env = {k: v for k, v in os.environ.items() if k != "SSH_AUTH_SOCK"}
    env.update(SSH_ASKPASS=askpass, SSH_ASKPASS_REQUIRE="force", LAB_PW=password)
    r = subprocess.run([*SSH, "-o", "PubkeyAuthentication=no", "-o", "GSSAPIAuthentication=no",
                        "-o", "PreferredAuthentications=password", "-o", "NumberOfPasswordPrompts=1",
                        f"{user}@{ip}", f"bash -c {shlex.quote(script)}"],
                       input=password + "\n", capture_output=True, text=True, timeout=300, env=env)
    return r.returncode, (r.stdout + r.stderr).strip()


def fields(out: str) -> dict:
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def main(test_file: str, report_file: str) -> int:
    with open(test_file) as fh:
        t = yaml.safe_load(fh)
    with open(SECRETS) as fh:
        sec = json.load(fh)
    h, ip = t["host"], t["host"]["ip"]
    dc = winrm.Session(f"https://{t['dc']['ip']}:5986/wsman", auth=("Administrator", sec["admin_password"]),
                       transport="ntlm", server_cert_validation="ignore")

    def dc_ps(script: str) -> str:
        r = dc.run_ps(script)
        if r.status_code:
            raise RuntimeError(f"{t['dc']['name']}: {r.std_err.decode(errors='replace')[-400:]}")
        return r.std_out.decode(errors="replace").strip()

    started = time.time()
    rows, failures = [], 0

    def record(ok: bool, area: str, check: str, observed: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {observed}", flush=True)

    print(f"--- the join ({h['name']})", flush=True)
    _, realm = ssh_key(ip, "realm list")
    # "permitted-logins: " is empty here: partition, not split, for keys without a value.
    r = {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in realm.splitlines()[1:])}
    record(r.get("configured") == "kerberos-member" and r.get("realm-name") == t["domain"].upper(), "join",
           f"realm {t['domain'].upper()} configured as a Kerberos member",
           f"{r.get('realm-name')} / {r.get('configured')}")
    record(r.get("login-policy") == "allow-permitted-logins" and r.get("permitted-groups") == t["logon_group"],
           "join", f"logon limited to the AD group {t['logon_group']}",
           f"{r.get('login-policy')}, groups: {r.get('permitted-groups') or '-'}, users: {r.get('permitted-logins') or '-'}")

    comp = json.loads(dc_ps(f"Get-ADComputer {h['name']} -Properties OperatingSystem, servicePrincipalName | "
                            # joined in PowerShell: 5.1 serialises an array property as {value, Count}
                            "Select-Object DistinguishedName, OperatingSystem, @{n='spn';e={$_.servicePrincipalName -join ';'}} | "
                            "ConvertTo-Json -Compress"))
    expected_dn = f"CN={h['name'].upper()},{t['computer_ou']},{','.join('DC=' + p for p in t['domain'].split('.'))}"
    record(comp["DistinguishedName"].lower() == expected_dn.lower(), "join", f"computer account in {t['computer_ou']}",
           comp["DistinguishedName"])
    spn = f"host/{h['fqdn']}"
    spns = comp["spn"].split(";")
    record(any(s.lower() == spn for s in spns), "join", f"SPN {spn} registered",
           f"{comp['OperatingSystem']}; {', '.join(spns)}")
    rc, out = ssh_key(ip, f"sudo kinit -k -c MEMORY:join-test '{h['name'].upper()}$' && echo KDC-OK")
    record(rc == 0 and "KDC-OK" in out, "join", "machine keytab accepted by the KDC (kinit -k)",
           "TGT issued for the computer account" if rc == 0 else out[-120:])

    # sssd registers the address on its first dyndns run, a few minutes after it starts.
    a_record = ""
    for _ in range(30):
        a_record = dc_ps(f"(Resolve-DnsName {h['fqdn']} -Type A -Server localhost -DnsOnly -ErrorAction SilentlyContinue).IPAddress")
        if a_record:
            break
        time.sleep(20)
    record(a_record == ip, "join", f"A record {h['fqdn']} in AD DNS (sssd dynamic update)", a_record or "(none after 10 min)")
    _, ts = ssh_key(ip, "timedatectl show -p NTPSynchronized --value; timedatectl show-timesync -p ServerName --value")
    sync, server = (ts.splitlines() + ["", ""])[:2]
    record(sync == "yes" and server.split(".")[0] in ("hq-dc01", "br-dc01"), "join", "clock synchronised from a DC",
           f"NTPSynchronized={sync}, server {server}")

    print("--- preparing the SSO check (smbclient)", flush=True)
    rc, out = ssh_key(ip, "command -v smbclient >/dev/null || sudo DEBIAN_FRONTEND=noninteractive apt-get -qq -y "
                          "install --no-install-recommends smbclient >/dev/null 2>&1; command -v smbclient")
    if rc:
        raise SystemExit(f"installing smbclient failed: {out[-300:]}")

    askdir = tempfile.mkdtemp(prefix="askpass-")
    askpass = os.path.join(askdir, "askpass.sh")
    with open(askpass, "w") as fh:
        fh.write('#!/bin/sh\nprintf \'%s\\n\' "$LAB_PW"\n')
    os.chmod(askpass, 0o700)
    try:
        for user, u in t["users"].items():
            print(f"--- SSH logon as {user} with the AD password", flush=True)
            since = int(time.time()) - 2
            script = USER_SCRIPT.replace("{fqdn}", h["fqdn"]).replace("{fs}", t["file_server"]).replace(
                "{share}", u.get("share", "IPC$"))
            rc, out = ssh_password(ip, user, sec["ad_test_user_password"], script, askpass)
            f = fields(out) if rc == 0 else {}
            if u["logon"] == "deny":
                _, log = ssh_key(ip, f"sudo journalctl --since @{since} --no-pager -o cat | "
                                     f"grep -m1 'pam_sss(sshd:account): Access denied for user {user}'")
                record(rc != 0 and bool(log), user, f"logon refused by sssd access control ({u['why']})",
                       log or f"rc={rc}: {out[-100:]}")
                continue
            record(rc == 0 and f.get("user") == user and bool(f.get("home")), user,
                   f"logon with the AD password ({u['why']})",
                   f"id {f.get('user')}, home {f.get('home') or '-'}" if rc == 0 else out[-120:])
            if rc:
                continue
            record(f.get("tgt", "").lower() == f"krbtgt/{t['domain']}@{t['domain']}".lower(), user,
                   "the password logon obtained a Kerberos TGT", f"{f.get('principal')}: {f.get('tgt') or 'no TGT'}")
            sudo_ok = f.get("sudo", "").strip() == "0"
            refused = "is not in the sudoers file" in f.get("sudo", "")
            record(sudo_ok if u["sudo"] == "allow" else refused, user, f"sudo {u['sudo']}",
                   f"uid {f['sudo'].strip()}" if sudo_ok else f.get("sudo", "?").strip()[:90])
            record(f.get("gssapi_ssh", "").strip() == user, user,
                   f"Kerberos SSO: SSH to {h['fqdn']} with the ticket only (gssapi-with-mic)",
                   f"logged on as {f.get('gssapi_ssh', '').strip()[:80] or '-'}")
            smb = f.get("smb", "")
            ok = smb == "blocks of size" if u["share_expect"] == "allow" else smb == "NT_STATUS_ACCESS_DENIED"
            record(ok, user, f"Kerberos SSO to Windows: \\\\{t['file_server'].split('.')[0]}\\{u['share']} {u['share_expect']}",
                   "share listed with the ticket" if smb == "blocks of size" else smb or "no answer")
    finally:
        os.remove(askpass)
        os.rmdir(askdir)

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    with open(report_file, "w") as fh:
        fh.write("# Linux domain join test report\n\n")
        fh.write(f"Generated by `scripts/linux-join-test.sh` from `tests/linux/join.yml` on {h['name']} (Ubuntu, "
                 "realmd/sssd): the join, then real SSH logons of domain users with their AD password - "
                 "group-based logon and sudo, and Kerberos single sign-on onward to SSH and to a Windows SMB share "
                 "without a second password.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed:.0f} s\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check, observed in rows:
            observed = observed.replace("|", "/")
            if "@" in observed:  # Kerberos principals: a code span, not an e-mail address (markdownlint MD034)
                observed = f"`{observed}`"
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check} | {observed} |\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed:.0f}s - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
