#!/usr/bin/env python3
"""Emulated network printer (issue #39): accepts raw print jobs (JetDirect, TCP 9100) the way a
real office printer does, and keeps each one so a test can check what arrived.

Each connection is one job, read until the sender closes it. The job is stored as
<STATE>/jobs/<UTC time>-<n>.prn, and one JSON line goes to <STATE>/jobs.log with its size,
SHA-256, sender and, when the driver sends PJL, the job name and user name. Only the newest
KEEP jobs are kept. Stopping the service is "the printer is offline" (docs/runbooks/printing.md).

Usage: print-device.py [--port 9100] [--state /var/lib/print-device] [--keep 200]
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import socketserver

PJL = {name: re.compile(rb'@PJL\s+(?:SET\s+)?' + key + rb'\s*=\s*"?([^"\r\n]*)"?', re.I)
       for name, key in (("pjl_user", rb"USERNAME"), ("pjl_job", rb"JOB\s+NAME"))}
MAX_JOB = 64 * 2**20  # a lab printer: refuse anything larger than 64 MB


class Job(socketserver.StreamRequestHandler):
    timeout = 120  # a sender that stalls this long has gone away

    def handle(self) -> None:
        srv: Printer = self.server  # type: ignore[assignment]
        data = bytearray()
        try:
            while len(data) <= MAX_JOB:
                chunk = self.rfile.read1(65536)
                if not chunk:
                    break
                data += chunk
        except OSError:  # timeout or reset: keep what came, flag it
            srv.record(self.client_address[0], bytes(data), complete=False)
            return
        srv.record(self.client_address[0], bytes(data), complete=len(data) <= MAX_JOB)


class Printer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, port: int, state: str, keep: int):
        super().__init__(("0.0.0.0", port), Job)
        self.jobs, self.log, self.keep, self.seq = os.path.join(state, "jobs"), os.path.join(state, "jobs.log"), keep, 0
        os.makedirs(self.jobs, mode=0o750, exist_ok=True)

    def record(self, peer: str, data: bytes, complete: bool) -> None:
        if not data:
            return  # a port check (connect and close), not a job
        self.seq += 1
        now = datetime.datetime.now(datetime.timezone.utc)
        name = f"{now:%Y%m%dT%H%M%S}-{self.seq:04d}.prn"
        with open(os.path.join(self.jobs, name), "wb") as fh:
            fh.write(data)
        entry = {"time": now.isoformat(timespec="seconds"), "file": name, "peer": peer, "bytes": len(data),
                 "sha256": hashlib.sha256(data).hexdigest(), "complete": complete}
        head = data[:8192]
        for key, rx in PJL.items():
            m = rx.search(head)
            if m:
                entry[key] = m.group(1).decode(errors="replace").strip()
        with open(self.log, "a") as fh:
            fh.write(json.dumps(entry) + "\n")
        for old in sorted(os.listdir(self.jobs))[:-self.keep]:
            os.remove(os.path.join(self.jobs, old))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=9100)
    ap.add_argument("--state", default=os.environ.get("STATE_DIRECTORY", "/var/lib/print-device"))
    ap.add_argument("--keep", type=int, default=200)
    a = ap.parse_args()
    with Printer(a.port, a.state, a.keep) as srv:
        srv.serve_forever()


if __name__ == "__main__":
    main()
