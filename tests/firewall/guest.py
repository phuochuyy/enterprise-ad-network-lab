#!/usr/bin/env python3
"""Guest Wi-Fi test (#41): a visitor's phone on the guest VLAN of hq-fw01, through the captive
portal, with real traffic from a probe VM (commands through the Proxmox guest agent).

1. DHCP: the probe gets an address, the gateway and DNS from the firewall.
2. Before login: a web page is redirected to the portal, HTTPS to the Internet is dropped.
3. A voucher, made the way reception makes it (the firewall's voucher provider). A wrong password
   is refused; the right one opens the Internet, and the firewall lists the session (who, IP, MAC).
4. After login, still nothing internal: DCs, file server, firewall GUI, printers, the Branch.
5. Bandwidth: a download and an upload stay under the per-guest limit, while an unshaped company
   client on the same line is faster (so the limit is the cap, not the line).
6. Logout closes the Internet; the voucher logs in again while valid; once its validity is over the
   session is cut and the voucher is refused.
The test voucher's password is never printed or written to the report.

Usage: guest.py <policy.yml> <report.md>      (scripts/guest-wifi-test.sh)
"""
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(REPO, "tests", "lib"))
sys.path.insert(0, HERE)
from pve import agent_exec, wait_ready  # noqa: E402
from remote import ssh_key  # noqa: E402
from run import install_probe  # noqa: E402

FW = "10.10.10.11"
GW = "172.16.70.1"
PORTAL = f"http://{GW}:8000/api/captiveportal/access"
PROVIDER = "Guest vouchers"
VALIDITY_S = 300
LIMIT_DOWN, LIMIT_UP = 10, 5  # Mbit/s per guest (host_vars/hq-fw01.yml opnsense_shaper_pipes)
DOWN_URL = "https://speed.cloudflare.com/__down?bytes=20000000"
UP_URL = "https://speed.cloudflare.com/__up"
# Real services that answer when reachable, so a timeout can only be the firewall.
INTERNAL = [("hq-dc01 SMB", "172.16.20.11", 445), ("hq-fs01 print RPC", "172.16.20.21", 135),
            ("firewall GUI", GW, 443), ("firewall SSH", GW, 22), ("hq-prn01 raw print", "172.16.35.50", 9100),
            ("br-dc01 LDAP (tunnel)", "172.17.20.11", 389)]


def fw_vouchers(php: str) -> str:
    """PHP against the firewall's voucher provider - what Services > Captive Portal > Vouchers does."""
    code = ('require_once "/usr/local/opnsense/mvc/script/load_phalcon.php"; '
            f'$v = (new \\OPNsense\\Auth\\AuthenticationFactory())->get("{PROVIDER}"); {php}')
    rc, out = ssh_key(FW, "php -r " + shlex.quote(code), user="root")
    if rc:
        raise RuntimeError(f"voucher provider: {out[-300:]}")
    return out.strip()


def main(policy_file: str, report_file: str) -> int:
    with open(policy_file) as fh:
        probes = yaml.safe_load(fh)["probes"]
    gst, usr = probes["hq-gst"]["vm_id"], probes["hq-usr"]["vm_id"]
    group = f"lab-test-{int(time.time())}"
    rows, failures, started = [], 0, time.time()

    def record(ok: bool, area: str, check: str, value: str) -> None:
        nonlocal failures
        failures += not ok
        rows.append((ok, area, check, value))
        print(f"    [{'PASS' if ok else 'FAIL'}] {area}: {check} - {value}", flush=True)

    def sh(vmid: int, cmd: str, timeout: float = 90) -> str:
        return agent_exec(vmid, ["bash", "-c", cmd], timeout=timeout)[1].strip()

    def https_ok(vmid: int = gst) -> str:
        return sh(vmid, "curl -s -o /dev/null --max-time 8 -w '%{http_code}' https://1.1.1.1/ || true")

    def logon(user: str, password: str) -> dict:
        out = sh(gst, f"curl -s --max-time 10 -X POST --data-urlencode user={shlex.quote(user)} "
                      f"--data-urlencode password={shlex.quote(password)} {PORTAL}/logon/0/")
        try:
            return json.loads(out)
        except ValueError:
            return {"clientState": f"no JSON: {out[:60]}"}

    def check(dst: str, port: int) -> str:
        return json.loads(sh(gst, f"/usr/local/bin/fwprobe check tcp {dst} {port}"))["result"]

    def sessions() -> list:
        rc, out = ssh_key(FW, "configctl captiveportal list_clients 0", user="root")
        return json.loads(out) if not rc and out.strip().startswith("[") else []

    print("--- probes", flush=True)
    for name in ("hq-gst", "hq-usr"):
        wait_ready(name, probes[name]["vm_id"])
        install_probe(probes[name]["vm_id"])

    print("--- 1. DHCP", flush=True)
    addr = sh(gst, "ip -4 -o addr show scope global | awk '{print $4}' | head -1")
    route = sh(gst, "ip route show default | awk '{print $3}' | head -1")
    dns = sh(gst, "resolvectl dns 2>/dev/null | grep -oE '([0-9]+\\.){3}[0-9]+' | sort -u | paste -sd,")
    m = re.match(r"172\.16\.70\.(\d+)/24", addr)
    record(bool(m) and 100 <= int(m.group(1)) <= 199, "dhcp", "address from the guest range 172.16.70.100-199", addr or "none")
    record(route == GW and dns == GW, "dhcp", f"gateway and DNS server are the firewall ({GW})", f"gateway {route}, DNS {dns}")
    ip = addr.split("/")[0]

    print("--- 2. before login", flush=True)
    for s in sessions():  # a session left by an earlier run would let this probe through
        if s.get("ipAddress") == ip:
            ssh_key(FW, f"configctl captiveportal disconnect {s['sessionId']}", user="root")
    redirect = sh(gst, "curl -s -o /dev/null --max-time 10 -w '%{http_code} %{redirect_url}' http://example.com/")
    record(redirect.startswith("302") and f"{GW}:8000" in redirect, "before login", "a web page is redirected to the portal", redirect)
    code = https_ok()
    record(code == "000", "before login", "HTTPS to the Internet is dropped", f"https://1.1.1.1 -> {code} (000 = no connection)")
    name = sh(gst, "getent hosts example.com | awk '{print $1}' | head -1")
    record(bool(name), "before login", "DNS answers (so the phone can find the portal)", f"example.com -> {name or 'no answer'}")
    # Port 443 of the firewall answers before login: the portal redirects it to its own page
    # (pf rdr to 127.0.0.1:8000, plain HTTP). Prove it is the portal and never the GUI's login.
    tls = sh(gst, f"curl -sk -o /dev/null --max-time 8 -w '%{{http_code}}' https://{GW}/ || true")
    # The portal's web server answers any request with a redirect to its login page (empty body).
    plain = sh(gst, f"curl -s -o /dev/null --max-time 8 -w '%{{http_code}} %{{redirect_url}}' http://{GW}:443/ || true")
    record(tls == "000" and plain.startswith("302") and f"{GW}:8000/index.html" in plain, "before login",
           "port 443 of the firewall is the portal, not the GUI", f"TLS -> {tls} (000 = no TLS server); plain HTTP on 443 -> {plain}")

    try:
        print("--- 3. voucher and login", flush=True)
        made = json.loads(fw_vouchers(f'echo json_encode($v->generateVouchers("{group}", 1, {VALIDITY_S}, 0));'))
        voucher = made[0]
        readable = re.fullmatch(r"[2-9A-HJ-NP-Za-km-np-z]+", voucher.get("username", "") + voucher.get("password", ""))
        record(bool(readable) and len(voucher.get("password", "")) >= 8, "voucher",
               f"voucher created, readable characters only (group {group}, valid {VALIDITY_S // 60} min from first use)",
               f"user {voucher['username']}, password {len(voucher.get('password', ''))} characters")
        r = logon(voucher["username"], voucher["password"] + "x")
        record(r.get("clientState") != "AUTHORIZED", "voucher", "a wrong password is refused", f"clientState {r.get('clientState')}")
        r = logon(voucher["username"], voucher["password"])
        t0 = time.time()
        record(r.get("clientState") == "AUTHORIZED", "voucher", "the voucher logs in", f"clientState {r.get('clientState')}")
        s = next((s for s in sessions() if s.get("ipAddress") == ip), {})
        record(s.get("userName") == voucher["username"], "voucher", "the firewall lists the session: voucher, IP, MAC",
               f"{s.get('userName')} {s.get('ipAddress')} {s.get('macAddress')}" if s else "no session")
        code = https_ok()
        record(code not in ("000", ""), "after login", "HTTPS to the Internet works", f"https://1.1.1.1 -> {code}")
        page = sh(gst, "curl -s -o /dev/null --max-time 10 -w '%{http_code} %{redirect_url}' http://example.com/")
        record(page.startswith("200"), "after login", "web pages load, no more redirect", page)

        print("--- 4. still nothing internal", flush=True)
        for label, dst, port in INTERNAL:
            res = check(dst, port)
            record(res == "timeout", "after login", f"no access to {label} ({dst}:{port})", res)

        print("--- 5. bandwidth", flush=True)
        down = float(sh(gst, f"curl -s -o /dev/null --max-time 60 -w '%{{speed_download}}' '{DOWN_URL}' || echo 0") or 0) * 8 / 1e6
        # Company clients resolve names at the DCs only (no firewall DNS for them): give curl the address.
        host = DOWN_URL.split("/")[2]
        v4 = sh(gst, f"getent ahostsv4 {host} | awk 'NR==1 {{print $1}}'")
        ref = float(sh(usr, f"curl -s -o /dev/null --max-time 60 --resolve {host}:443:{v4} -w '%{{speed_download}}' '{DOWN_URL}' "
                            "|| echo 0") or 0) * 8 / 1e6
        record(0 < down <= LIMIT_DOWN * 1.05, "bandwidth", f"download at most {LIMIT_DOWN} Mbit/s per guest", f"{down:.1f} Mbit/s (20 MB)")
        record(ref > down * 1.5, "bandwidth", "an unshaped company client on the same line is faster (the limit is the cap)",
               f"hq-usr probe {ref:.1f} Mbit/s")
        up = float(sh(gst, "head -c 8000000 /dev/urandom > /tmp/up.bin; "
                           f"curl -s -o /dev/null --max-time 60 -w '%{{speed_upload}}' -X POST --data-binary @/tmp/up.bin '{UP_URL}' || echo 0")
                   or 0) * 8 / 1e6
        record(0 < up <= LIMIT_UP * 1.05, "bandwidth", f"upload at most {LIMIT_UP} Mbit/s per guest", f"{up:.1f} Mbit/s (8 MB)")

        print("--- 6. logout and expiry", flush=True)
        # A form POST like the portal page's own logout button (a bare POST got the HTML page back).
        out = sh(gst, f"curl -s --max-time 10 -X POST -d '' {PORTAL}/logoff/0/")
        try:
            j = json.loads(out)
            state = j.get("clientState") or j.get("terminateCause") or json.dumps(j)[:40]
        except ValueError:
            state = f"no JSON: {out[:40]}"
        code = https_ok()
        record(code == "000" and state != "AUTHORIZED", "session", "logout closes the Internet", f"logoff -> {state}; https -> {code}")
        r = logon(voucher["username"], voucher["password"])
        record(r.get("clientState") == "AUTHORIZED", "session", "the voucher logs in again while it is valid",
               f"clientState {r.get('clientState')}, {int(time.time() - t0)} s after first use")
        wait = t0 + VALIDITY_S + 60 - time.time()
        print(f"    waiting {wait:.0f} s for the voucher to expire", flush=True)
        time.sleep(max(0, wait))
        code = https_ok()
        left = [s for s in sessions() if s.get("ipAddress") == ip]
        record(code == "000" and not left, "session", f"after {VALIDITY_S // 60} min the session is cut",
               f"https -> {code}; sessions for {ip}: {len(left)}")
        r = logon(voucher["username"], voucher["password"])
        record(r.get("clientState") != "AUTHORIZED", "session", "the expired voucher is refused", f"clientState {r.get('clientState')}")
    finally:
        fw_vouchers(f'$v->dropVoucherGroup("{group}");')
        for s in sessions():
            if s.get("ipAddress") == ip:
                ssh_key(FW, f"configctl captiveportal disconnect {s['sessionId']}", user="root")

    elapsed = time.time() - started
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs"],
                      capture_output=True, text=True).stdout.strip():
        commit += " (dirty - uncommitted changes)"
    with open(report_file, "w") as fh:
        fh.write("# Guest Wi-Fi test report\n\n")
        fh.write("Generated by `scripts/guest-wifi-test.sh` (issue #41): a probe VM on the guest VLAN of hq-fw01 goes "
                 "through DHCP, the captive portal and a voucher's whole life; an unshaped company client is the "
                 "bandwidth reference. Design: [guest-wifi.md](guest-wifi.md). The voucher's password is not recorded.\n\n")
        fh.write(f"- Run: {datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} - commit `{commit}`\n")
        fh.write(f"- Result: **{len(rows) - failures}/{len(rows)} passed** in {elapsed / 60:.0f} min\n\n")
        fh.write("| | Area | Check | Observed |\n| --- | --- | --- | --- |\n")
        for ok, area, check_, value in rows:
            observed = " ".join(str(value).replace("|", "/").split()) or "-"
            observed = re.sub(r"(https?://\S+)", r"`\1`", observed)  # markdownlint MD034: no bare URLs
            fh.write(f"| {'✅' if ok else '❌'} | {area} | {check_} | {observed} |\n")
    print(f"--- {len(rows) - failures}/{len(rows)} passed in {elapsed / 60:.0f} min - report: {report_file}")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
