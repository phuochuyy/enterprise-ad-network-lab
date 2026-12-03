#!/usr/bin/env python3
"""Memory budget, guardrail and telemetry for the lab host (docs/host/memory.md, ADR-0006).

The lab deliberately runs more guest RAM than the host has. This tool makes that safe and
measurable. It only READS: /proc on the host and the Proxmox API (Terraform token).

  budget                       print the host's guest-memory budget
  preflight --want "IDS" [--managed "IDS"] [--extra-mb N]
                               would these VMs (plus N MB of VMs a test will create) fit?
                               (exit 2 = over budget; nothing is started)
  watch --out FILE [--interval S]
                               append one JSON sample per interval until SIGINT/SIGTERM
  report FILE [--title T]      markdown summary of a watch file (exit 1 = guardrail breached)
  pressure                     is the host under memory pressure right now? (JSON, for tests
                               that measure timings: an RTO measured while swapping is not valid)

Budget = MemTotal - host reserve + swap_fraction x disk swap + zram credit. The zram credit is
what compression gains: zram size x (1 - 1/ZRAM_RATIO), with a conservative ratio of 2.0 where the
A/B run measured 2.8. KSM stays a bonus, measured but not budgeted: its savings vary with the
guest mix.
A VM's floor is its ballooning minimum (`balloon`), or all of `memory` when ballooning is off.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import ssl
import sys
import time
import urllib.parse
import urllib.request

API = "https://127.0.0.1:8006/api2/json/nodes/pve"
TOKEN_FILE = os.path.expanduser(os.environ.get("TOKEN_FILE", "~/.config/pve/terraform-token.json"))
HOST_RESERVE_MB = int(os.environ.get("LAB_MEM_RESERVE_MB", "2048"))  # PVE daemons, desktop, tools
SWAP_FRACTION = float(os.environ.get("LAB_MEM_SWAP_FRACTION", "0.5"))  # most swap a run may use
ZRAM_RATIO = float(os.environ.get("LAB_MEM_ZRAM_RATIO", "2.0"))  # conservative: 2.8 measured (ADR-0006)
PSI_FULL_LIMIT = 10.0  # % of time all tasks stalled on memory (avg10) that fails a run
PRESSURE_PSI_SOME = 2.0  # avg60 % above which timings are flagged as measured under pressure
PRESSURE_SWAPIN = 100  # pages/s swapped in above which timings are flagged
PAGE_KB = 4


# ---------------------------------------------------------------- parsing (pure, unit tested)
def parse_meminfo(text: str) -> dict[str, int]:
    """/proc/meminfo -> {key: kB}."""
    out = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if rest.strip():
            out[key] = int(rest.split()[0])
    return out


def parse_swaps(text: str) -> list[dict]:
    """/proc/swaps -> [{name, size_kb, used_kb, zram}]."""
    rows = []
    for line in text.splitlines()[1:]:
        f = line.split()
        if len(f) >= 4:
            rows.append({"name": f[0], "size_kb": int(f[2]), "used_kb": int(f[3]),
                         "zram": "/zram" in f[0]})
    return rows


def parse_psi(text: str) -> dict[str, dict[str, float]]:
    """/proc/pressure/memory -> {"some": {"avg10": .., "avg60": ..}, "full": {...}}."""
    out = {}
    for line in text.splitlines():
        kind, *fields = line.split()
        out[kind] = {k: float(v) for k, v in (f.split("=") for f in fields) if k != "total"}
    return out


def parse_vmstat(text: str, keys=("pswpin", "pswpout")) -> dict[str, int]:
    vals = dict(line.split() for line in text.splitlines() if line.split()[0] in keys)
    return {k: int(v) for k, v in vals.items()}


def budget(meminfo: dict[str, int], swaps: list[dict], reserve_mb: int = HOST_RESERVE_MB,
           swap_fraction: float = SWAP_FRACTION, zram_ratio: float = ZRAM_RATIO) -> dict:
    total_mb = meminfo["MemTotal"] // 1024
    disk_swap_mb = sum(s["size_kb"] for s in swaps if not s["zram"]) // 1024
    allowed_swap_mb = int(disk_swap_mb * swap_fraction)
    zram_mb = sum(s["size_kb"] for s in swaps if s["zram"]) // 1024
    zram_credit_mb = int(zram_mb * (1 - 1 / zram_ratio)) if zram_ratio > 1 else 0
    return {"mem_total_mb": total_mb, "reserve_mb": reserve_mb, "disk_swap_mb": disk_swap_mb,
            "swap_fraction": swap_fraction, "allowed_swap_mb": allowed_swap_mb,
            "zram_mb": zram_mb, "zram_credit_mb": zram_credit_mb,
            "budget_mb": total_mb - reserve_mb + allowed_swap_mb + zram_credit_mb}


def vm_floor_mb(cfg: dict) -> int:
    """Lowest RAM the host can squeeze a running VM to: its balloon floor, else all of it.

    Proxmox: balloon=0 disables the balloon device; balloon unset means min = max."""
    memory = int(cfg.get("memory", 512))
    balloon = int(cfg.get("balloon", memory) or 0)
    return balloon if 0 < balloon < memory else memory


def plan(want: dict[int, dict], others: dict[int, dict], bud: dict, extra_mb: int = 0) -> dict:
    """want/others: {vmid: config}. others = running VMs the profile switch will not stop.
    extra_mb: VMs that do not exist yet (test probes), counted at full size."""
    rows = []
    for group, vms in (("profile", want), ("other running", others)):
        for vmid, cfg in sorted(vms.items()):
            rows.append({"vmid": vmid, "name": cfg.get("name") or cfg.get("hostname", "?"), "group": group,
                         "memory_mb": int(cfg.get("memory", 512)), "floor_mb": vm_floor_mb(cfg)})
    if extra_mb:
        rows.append({"vmid": 0, "name": "(to create)", "group": "extra",
                     "memory_mb": extra_mb, "floor_mb": extra_mb})
    alloc = sum(r["memory_mb"] for r in rows)
    floor = sum(r["floor_mb"] for r in rows)
    return {"rows": rows, "alloc_mb": alloc, "floor_mb": floor, "budget_mb": bud["budget_mb"],
            "headroom_mb": bud["budget_mb"] - floor, "fits": floor <= bud["budget_mb"],
            "overcommit": round(alloc / bud["mem_total_mb"], 2)}


def summarize(samples: list[dict]) -> dict:
    """Peak / worst values of a watch run, and the guardrail verdict."""
    if not samples:
        raise ValueError("no samples")
    first, last = samples[0], samples[-1]
    swap_total = max(s["swap_total_mb"] for s in samples)
    peak_swap = max(s["swap_used_mb"] for s in samples)
    # The guardrail limits swap on DISK. Samples from before zram existed have no disk fields: all
    # their swap was on disk.
    disk_total = max(s.get("disk_swap_total_mb", s["swap_total_mb"]) for s in samples)
    peak_disk = max(s.get("disk_swap_used_mb", s["swap_used_mb"]) for s in samples)
    secs = max(last["ts"] - first["ts"], 1)
    vms: dict[str, dict] = {}
    for s in samples:
        for vmid, v in s["vms"].items():
            agg = vms.setdefault(vmid, {"name": v["name"], "maxmem_mb": v["maxmem_mb"],
                                        "min_balloon_mb": v["balloon_mb"], "peak_rss_mb": 0})
            agg["min_balloon_mb"] = min(agg["min_balloon_mb"], v["balloon_mb"])
            agg["peak_rss_mb"] = max(agg["peak_rss_mb"], v["mem_mb"])
    out = {
        "samples": len(samples), "duration_s": secs,
        "mem_total_mb": first["mem_total_mb"],
        "min_mem_avail_mb": min(s["mem_avail_mb"] for s in samples),
        "swap_total_mb": swap_total, "peak_swap_mb": peak_swap,
        "peak_swap_pct": round(100 * peak_swap / swap_total, 1) if swap_total else 0.0,
        "disk_swap_total_mb": disk_total, "peak_disk_swap_mb": peak_disk,
        "peak_disk_swap_pct": round(100 * peak_disk / disk_total, 1) if disk_total else 0.0,
        "peak_zram_mem_mb": max(s.get("zram_mem_mb", 0) for s in samples),
        "peak_ksm_saved_mb": max(s["ksm_saved_mb"] for s in samples),
        "max_psi_some10": max(s["psi_some10"] for s in samples),
        "max_psi_full10": max(s["psi_full10"] for s in samples),
        "swapin_mb": (last["pswpin"] - first["pswpin"]) * PAGE_KB // 1024,
        "swapout_mb": (last["pswpout"] - first["pswpout"]) * PAGE_KB // 1024,
        "peak_alloc_mb": max(sum(v["maxmem_mb"] for v in s["vms"].values()) for s in samples),
        "vms": vms,
    }
    out["peak_overcommit"] = round(out["peak_alloc_mb"] / out["mem_total_mb"], 2)
    out["balloon_reclaimed_mb"] = sum(v["maxmem_mb"] - v["min_balloon_mb"] for v in vms.values())
    out["ok_swap"] = out["peak_disk_swap_pct"] <= 100 * SWAP_FRACTION
    out["ok_psi"] = out["max_psi_full10"] < PSI_FULL_LIMIT
    out["ok"] = out["ok_swap"] and out["ok_psi"]
    return out


def classify_pressure(psi_some60: float, swapin_per_s: float) -> str:
    return "present" if psi_some60 > PRESSURE_PSI_SOME or swapin_per_s > PRESSURE_SWAPIN else "none"


# ---------------------------------------------------------------- host / API access
def _read(path: str) -> str:
    with open(path) as fh:
        return fh.read()


def api(path: str) -> object:
    with open(TOKEN_FILE) as fh:
        tok = json.load(fh)
    req = urllib.request.Request(
        f"{API}/{path}",
        headers={"Authorization": f"PVEAPIToken={tok['full-tokenid']}={tok['value']}"})
    ctx = ssl._create_unverified_context()  # loopback to the host's self-signed certificate
    with urllib.request.urlopen(req, context=ctx, timeout=20) as resp:
        return json.load(resp)["data"]


def host_budget() -> dict:
    return budget(parse_meminfo(_read("/proc/meminfo")), parse_swaps(_read("/proc/swaps")))


def disk_swap(swaps: list[dict]) -> dict:
    """Swap on disk only: the slow kind the guardrail limits (zram is compressed RAM)."""
    disk = [x for x in swaps if not x["zram"]]
    return {"disk_swap_total_mb": sum(x["size_kb"] for x in disk) // 1024,
            "disk_swap_used_mb": sum(x["used_kb"] for x in disk) // 1024}


def zram_mem_mb() -> int:
    """RAM used by all zram devices (mm_stat field 3, mem_used_total, bytes)."""
    total = 0
    for dev in (d for d in os.listdir("/sys/block") if d.startswith("zram")):
        try:
            total += int(_read(f"/sys/block/{dev}/mm_stat").split()[2])
        except (OSError, IndexError, ValueError):
            pass
    return total // 2**20


def sample() -> dict:
    mi = parse_meminfo(_read("/proc/meminfo"))
    psi = parse_psi(_read("/proc/pressure/memory"))
    vs = parse_vmstat(_read("/proc/vmstat"))
    vms = {}
    for kind, vm in guests():
        if vm.get("status") != "running" or vm.get("template"):
            continue
        cur = api(f"{kind}/{vm['vmid']}/status/current")
        maxmem = cur["maxmem"] // 2**20
        actual = (cur.get("ballooninfo") or {}).get("actual")
        vms[str(vm["vmid"])] = {"name": cur.get("name", "?"), "maxmem_mb": maxmem,
                                "balloon_mb": actual // 2**20 if actual else maxmem,
                                "mem_mb": cur.get("mem", 0) // 2**20}
    return {
        "ts": int(time.time()),
        "mem_total_mb": mi["MemTotal"] // 1024, "mem_avail_mb": mi["MemAvailable"] // 1024,
        "swap_total_mb": mi["SwapTotal"] // 1024,
        "swap_used_mb": (mi["SwapTotal"] - mi["SwapFree"]) // 1024,
        **disk_swap(parse_swaps(_read("/proc/swaps"))),
        "zram_mem_mb": zram_mem_mb(),
        "ksm_saved_mb": int(_read("/sys/kernel/mm/ksm/pages_sharing")) * PAGE_KB // 1024,
        "psi_some10": psi["some"]["avg10"], "psi_full10": psi["full"]["avg10"],
        "pswpin": vs["pswpin"], "pswpout": vs["pswpout"],
        "vms": vms,
    }


# ---------------------------------------------------------------- commands
def cmd_budget(_args) -> int:
    print(json.dumps(host_budget(), indent=2))
    return 0


def cmd_preflight(args) -> int:
    want_ids = {int(x) for x in args.want.split()}
    managed = {int(x) for x in args.managed.split()} | want_ids
    kinds = {int(vm["vmid"]): kind for kind, vm in guests()}
    running = {int(vm["vmid"]) for _, vm in guests() if vm.get("status") == "running"}
    want = {i: api(f"{kinds[i]}/{i}/config") for i in want_ids if i in kinds}
    others = {i: api(f"{kinds[i]}/{i}/config") for i in running - managed}
    p = plan(want, others, host_budget(), args.extra_mb)
    for r in p["rows"]:
        print(f"  {r['vmid']:>5} {r['name']:<12} {r['group']:<13} "
              f"{r['memory_mb']:>6} MB  floor {r['floor_mb']:>6} MB")
    print(f"allocated {p['alloc_mb']} MB ({p['overcommit']}x RAM), floor {p['floor_mb']} MB, "
          f"budget {p['budget_mb']} MB, headroom {p['headroom_mb']} MB")
    if not p["fits"]:
        print(f"REFUSED: the floor exceeds the memory budget by {-p['headroom_mb']} MB "
              "(docs/host/memory.md)", file=sys.stderr)
        return 2
    return 0


def guests() -> list[tuple[str, dict]]:
    """Every guest on the node with its API kind: VMs (qemu) and containers (lxc, the emulated
    printers of issue #39). A container has no balloon: its floor is all of its memory."""
    return [(kind, g) for kind in ("qemu", "lxc") for g in api(kind)]


def cmd_watch(args) -> int:
    stop = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.append(1))
    with open(args.out, "a", buffering=1) as fh:
        while not stop:
            try:
                fh.write(json.dumps(sample(), separators=(",", ":")) + "\n")
            except OSError as exc:  # an API hiccup must not end a long recording
                print(f"lab-mem watch: sample skipped: {exc}", file=sys.stderr)
            for _ in range(int(args.interval * 10)):
                if stop:
                    break
                time.sleep(0.1)
    return 0


def render(s: dict, title: str) -> str:
    mark = lambda ok: "PASS" if ok else "FAIL"  # noqa: E731
    lines = [
        f"# {title}", "",
        f"{s['samples']} samples over {s['duration_s'] // 60} min. Guardrail: disk swap <= "
        f"{int(100 * SWAP_FRACTION)}% and PSI full avg10 < {PSI_FULL_LIMIT}% "
        "(docs/host/memory.md).", "",
        "| Metric | Value | Check |", "| --- | --- | --- |",
        f"| Host RAM | {s['mem_total_mb']} MB | |",
        f"| Peak guest RAM allocated | {s['peak_alloc_mb']} MB ({s['peak_overcommit']}x RAM) | |",
        f"| Lowest MemAvailable | {s['min_mem_avail_mb']} MB | |",
        f"| Peak swap on disk | {s['peak_disk_swap_mb']} / {s['disk_swap_total_mb']} MB "
        f"({s['peak_disk_swap_pct']}%) | {mark(s['ok_swap'])} |",
        f"| Peak swap, all devices (disk + zram) | {s['peak_swap_mb']} / {s['swap_total_mb']} MB "
        f"({s['peak_swap_pct']}%) | |",
        f"| Swapped in / out during the run | {s['swapin_mb']} / {s['swapout_mb']} MB | |",
        f"| Max PSI memory some / full (avg10) | {s['max_psi_some10']}% / "
        f"{s['max_psi_full10']}% | {mark(s['ok_psi'])} |",
        f"| Peak KSM savings | {s['peak_ksm_saved_mb']} MB | |",
        f"| Peak zram RAM use | {s['peak_zram_mem_mb']} MB | |",
        f"| RAM reclaimed by ballooning (max) | {s['balloon_reclaimed_mb']} MB | |",
        "", "| VMID | VM | Allocated | Lowest balloon | Peak used (host view) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for vmid, v in sorted(s["vms"].items(), key=lambda kv: int(kv[0])):
        lines.append(f"| {vmid} | {v['name']} | {v['maxmem_mb']} MB | {v['min_balloon_mb']} MB "
                     f"| {v['peak_rss_mb']} MB |")
    lines += ["", f"Verdict: **{mark(s['ok'])}**"]  # print() adds the final newline
    return "\n".join(lines)


def cmd_report(args) -> int:
    with open(args.file) as fh:
        samples = [json.loads(line) for line in fh if line.strip()]
    s = summarize(samples)
    print(render(s, args.title))
    return 0 if s["ok"] else 1


def cmd_pressure(_args) -> int:
    v1 = parse_vmstat(_read("/proc/vmstat"))
    time.sleep(10)
    v2 = parse_vmstat(_read("/proc/vmstat"))
    psi = parse_psi(_read("/proc/pressure/memory"))
    rate = (v2["pswpin"] - v1["pswpin"]) / 10
    print(json.dumps({"pressure": classify_pressure(psi["some"]["avg60"], rate),
                      "psi_some60": psi["some"]["avg60"], "swapin_pages_per_s": rate}))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("budget").set_defaults(fn=cmd_budget)
    p = sub.add_parser("preflight")
    p.add_argument("--want", required=True, help="VMIDs that will run (space separated)")
    p.add_argument("--managed", default="", help="VMIDs the caller stops if not wanted")
    p.add_argument("--extra-mb", type=int, default=0, help="RAM of VMs the caller will create")
    p.set_defaults(fn=cmd_preflight)
    p = sub.add_parser("watch")
    p.add_argument("--out", required=True)
    p.add_argument("--interval", type=float, default=10)
    p.set_defaults(fn=cmd_watch)
    p = sub.add_parser("report")
    p.add_argument("file")
    p.add_argument("--title", default="Host memory during the run")
    p.set_defaults(fn=cmd_report)
    sub.add_parser("pressure").set_defaults(fn=cmd_pressure)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
