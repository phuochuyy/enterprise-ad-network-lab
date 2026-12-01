# Walkthrough: network and Active Directory with the admin tools

About 6 minutes, one window at a time. It uses the tools an admin uses every day: the Proxmox
web UI, the OPNsense web GUI, and RSAT on **br-cl01** (`scripts/ansible.sh playbooks/admin-tools.yml`).

Before you record:

- Run the `ad-lab` profile (`hyperv-ha-dr-lab/scripts/lab-profile.sh ad-lab`).
- Passwords are in `~/.config/lab/secrets.json`: `admin_password` for `CORP\Administrator`,
  `ad_test_user_password` for the `u.*` users, `opnsense_root_password` for the firewalls.
- In production, Tier 0 is administered from a dedicated PAW. The lab uses its one client for
  both roles; say so when it comes up.

| Scene | Where | What to show |
| --- | --- | --- |
| 1. The estate | Proxmox `https://127.0.0.1:8006` | VM list and tags. hq-dc01 → Hardware: 2048 MB, ballooning off ("Tier 0: fixed RAM") |
| 2. Segmentation | OPNsense `https://10.10.10.11` | Interfaces → Overview: VLAN 10/20/30/40 |
| 2. Segmentation | Firewall → Rules → USERS | Only AD, SMB to the file server and web: deny by default |
| 2. Segmentation | VPN → WireGuard → Status | Peer br-fw01 with a recent handshake |
| 3. Identity | br-cl01 (Proxmox console) → **Active Directory Users and Computers** | OU tree. Create `u.demo01` in `CORP\HQ\Users` and add it to `G-Sales` (AGDLP) |
| 3. Identity | **Group Policy Management** | `CORP-U-DriveMaps` (P: for everyone, S: for Sales) and `CORP-C-WorkstationBaseline` (no USB storage) |
| 3. Identity | Sign in as `CORP\u.demo01` → File Explorer | P: and S: are mapped. Finance is not even listed (access-based enumeration) |
| 4. Failure | **DHCP** console | Failover `HQ-BRANCH-DHCP`: **Normal** |
| 4. Failure | Proxmox → hq-dc01 → **Shutdown** | Simulate losing the HQ DC (runbook `docs/runbooks/dc-failure.md`) |
| 4. Failure | br-cl01: `ipconfig /renew`, `nltest /dsgetdc:corp.huylab.internal` | Leases and logons keep working on br-dc01. DHCP console: *Communication interrupted* |
| 4. Failure | Proxmox → hq-dc01 → **Start** | About 3 min later the failover is **Normal** again |
| 5. Proof | GitHub README | Test results: firewall policy 58/58, DHCP failover 42/42, the drills |
