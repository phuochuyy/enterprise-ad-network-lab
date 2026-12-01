# Host memory during the release check

155 samples over 26 min. Guardrail: disk swap <= 50% and PSI full avg10 < 10.0% (docs/host/memory.md).

| Metric | Value | Check |
| --- | --- | --- |
| Host RAM | 23806 MB | |
| Peak guest RAM allocated | 15872 MB (0.67x RAM) | |
| Lowest MemAvailable | 6486 MB | |
| Peak swap on disk | 0 / 8191 MB (0.0%) | PASS |
| Peak swap, all devices (disk + zram) | 2591 / 12287 MB (21.1%) | |
| Swapped in / out during the run | 214 / 287 MB | |
| Max PSI memory some / full (avg10) | 2.33% / 2.33% | PASS |
| Peak KSM savings | 4378 MB | |
| Peak zram RAM use | 1101 MB | |
| RAM reclaimed by ballooning (max) | 0 MB | |

| VMID | VM | Allocated | Lowest balloon | Peak used (host view) |
| --- | --- | --- | --- | --- |
| 101 | hq-fw01 | 1024 MB | 1024 MB | 454 MB |
| 102 | br-fw01 | 1024 MB | 1024 MB | 559 MB |
| 201 | hq-dc01 | 2048 MB | 2048 MB | 2033 MB |
| 202 | br-dc01 | 2048 MB | 2048 MB | 2030 MB |
| 211 | hq-fs01 | 2048 MB | 2048 MB | 1031 MB |
| 221 | hq-lnx01 | 1024 MB | 1024 MB | 510 MB |
| 231 | br-cl01 | 3072 MB | 3072 MB | 3111 MB |
| 951 | hq-prb01 | 512 MB | 512 MB | 455 MB |
| 952 | hq-prb02 | 512 MB | 512 MB | 434 MB |
| 953 | hq-prb03 | 512 MB | 512 MB | 508 MB |
| 954 | hq-prb04 | 512 MB | 512 MB | 426 MB |
| 955 | br-prb01 | 512 MB | 512 MB | 504 MB |
| 956 | br-prb02 | 512 MB | 512 MB | 432 MB |
| 957 | hq-prb05 | 512 MB | 512 MB | 512 MB |
| 961 | hq-prb06 | 512 MB | 512 MB | 524 MB |
| 962 | br-prb03 | 512 MB | 512 MB | 492 MB |
| 963 | hq-prb07 | 512 MB | 512 MB | 543 MB |
| 964 | br-prb04 | 512 MB | 512 MB | 543 MB |

Verdict: **PASS**
