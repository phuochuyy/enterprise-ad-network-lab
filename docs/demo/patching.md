# Walkthrough: patching the estate in rings

About 6 minutes, recorded one window at a time. What it shows: a patch rollout that an admin runs,
watches and verifies with the usual tools, with no surprise reboots and a domain that never
loses its last DC.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. Before | Proxmox console of **hq-fs01**: `sconfig` | Menu header *OS version* `20348.587`; option **6 Windows Update** lists the pending updates |
| 2. Before | **br-cl01**: Settings → Windows Update → *Update history* | The client has never been patched since its build |
| 3. The plan | Terminal on the admin host: `less docs/patching/README.md` | The rings (pilot → branch DC → HQ file server and PDC) and the gates |
| 4. Rehearsal | Terminal: `scripts/patch.sh -e patch_dry_run=true` | Every host gated, nothing installed: "Dry run" in the report |
| 5. The safety net | Terminal: `scripts/patch-gate-test.sh` | A failure injected on br-dc01 stops the rollout: the pilot ring is done, HQ is untouched (`docs/patching/gate-test-report.md`) |
| 6. The real run | Terminal: `scripts/patch.sh`, next to the **Proxmox** web UI | Proxmox → hq-lnx01 → **Snapshots**: `prepatch-…` appears before patching. Tasks panel: one VM at a time reboots, never both DCs |
| 7. During | **DHCP** console on br-cl01 (RSAT) while hq-dc01 reboots | The failover relationship shows *Communication interrupted*, then **Normal** again before the playbook moves on |
| 8. After | Proxmox console of hq-fs01: `sconfig` | The new *OS version*; option 6: no pending updates |
| 9. Proof | GitHub: `docs/patching/patch-report.md` | Per host: build before → after, updates installed, reboot, duration, gates |

Say in scene 6: "A DC is never snapshotted. Reverting a DC would be a USN rollback, so the
rollback for a DC is uninstalling the update or restoring from backup."
