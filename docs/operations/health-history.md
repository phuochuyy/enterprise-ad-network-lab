# Weekly health check history

One row per run of `scripts/weekly-health-check.sh`, newest last. The latest report: [weekly-health-report.md](weekly-health-report.md).

| Run | Commit | Result | FAIL | WARN | OK | SKIP | Findings |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-03 03:53 | `d179387` | FAIL | 1 | 4 | 77 | 0 | W5 br-cl01: reachable over WinRM; W5 hq-dc01: no unexpected shutdown or disk error in 7 days; W10 IT lead: Internet - main line (fibre 300/300 Mbit/s, static IP) (Example ISP A); W10 IT lead: Internet - backup line (ADSL/4G, the second WAN of the firew (Example ISP B); W10 IT technician: UPS mainten |
| 2026-12-03 03:54 | `cd49002` | WARN | 0 | 4 | 84 | 0 | W5 hq-dc01: no unexpected shutdown or disk error in 7 days; W10 IT lead: Internet - main line (fibre 300/300 Mbit/s, static IP) (Example ISP A); W10 IT lead: Internet - backup line (ADSL/4G, the second WAN of the firew (Example ISP B); W10 IT technician: UPS maintenance (HQ server room, Branch rack; |
<!-- health-history:rows -->
