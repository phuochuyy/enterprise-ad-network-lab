# Role `linux_domain_member`

Joins an Ubuntu server to the lab domain with **realmd** (adcli) and **sssd**, applied by
`playbooks/linux.yml` (issue #10). The AD groups it relies on are created by `ad_identities`
from `linux_access` in `group_vars/all.yml`.

| What | How |
| --- | --- |
| Join | `realm join --membership-software=adcli`, computer account in `ad_ou` (OU=Servers,OU=HQ), only when `realm list` does not show the domain |
| Identities | sssd `id_provider = ad`, UID/GID mapped from the SID (`ldap_id_mapping`): the same on every Linux host, nothing to store in AD; short names (`u.it01`) |
| Who may log on | sssd `access_provider = simple`, `simple_allow_groups = dl-lnx-logon` (members: G-IT-Admins, G-Finance). Local accounts are not affected |
| Who may sudo | `/etc/sudoers.d/ad-sudo`: `%dl-lnx-sudo` (members: G-IT-Admins), with the user's password; checked with `visudo` before it is installed |
| SSH | Passwords (PAM → sssd → Kerberos) and GSSAPI for domain users; local accounts have no password |
| Kerberos | `/etc/krb5.conf` with the realm, KDCs from DNS, `rdns = false`; the logon stores the user's TGT |
| Time | systemd-timesyncd from the DCs (Kerberos tolerates 5 min of skew) |
| DNS | sssd registers the host's A record in AD DNS (secure update with the machine account) |

Both groups are **domain local** groups holding **global** role groups, as for the file shares
(AGDLP). Access to a server changes by changing a role group's membership, never the server.

Proof: `scripts/linux-join-test.sh` → `docs/linux/join-test-report.md`. Real SSH logons with the
AD password. Logon and sudo are allowed or refused per group, and the refusal must come from
sssd's access control (read from the journal). The logon's ticket then logs on again over SSH
with GSSAPI only and opens an SMB share on hq-fs01, with no second password.

## Pitfalls found while building it

1. **The Ubuntu cloud image turns passwords off for SSH** in
   `/etc/ssh/sshd_config.d/60-cloudimg-settings.conf`. For sshd the *first* value of a keyword
   wins, so the role's `10-ad-logon.conf` is sorted before it. Local accounts stay key-only,
   because they have no password.
2. **sssd lowercases AD names** (`case_sensitive = false` is the AD provider's default):
   `DL-LNX-Sudo` is `dl-lnx-sudo` for NSS. Hence the lowercase sudoers and
   `simple_allow_groups` entries.
3. **The first DNS update is delayed.** sssd schedules its first dynamic DNS update about five
   minutes after it starts, so the A record is missing right after the join. The test waits for
   it, up to 10 min.
4. **`/etc/hosts` maps the FQDN to 127.0.1.1.** This is cloud-init's `manage_etc_hosts`, which
   Proxmox sets and which rewrites the file on every boot. It is harmless here. sssd registers
   the address of the interface it uses to reach the DC (172.16.20.61). SSH with GSSAPI to the
   FQDN works locally, and other hosts use DNS.
5. **`/etc/systemd/timesyncd.conf.d/` does not exist** on the cloud image; the role creates it.
6. **The Terraform module wrote an empty `dns` block** for DHCP clients. Proxmox does not store
   it, so every plan showed a change on br-cl01. The block is now only written when DNS is set
   (unit test added). hq-lnx01 sets it: it gets the DCs as resolvers from its first boot.
7. **`sssctl domain-status` needs the InfoPipe responder.** It tells which DC sssd uses and
   whether it is online, the first triage step in the runbooks. Adding `ifp` to `services`
   without the **`sssd-dbus`** package made sssd refuse to start: *Could not restart critical
   service [ifp]*. Every domain logon failed until the package was added.
8. **A failed restart stayed failed.** The handler restarts sssd only when its config changes,
   so the next converge did not notice that sssd was down. The role now also ensures that sssd
   is started and enabled on every run.
9. **sssd went offline when hq-dc01 died, although br-dc01 was up** (dc-failure drill, v1.1.0
   release check; it had passed by luck before). sssd asks systemd-resolved, and resolved's first
   query after its DNS server dies waits for that server before moving to the next one: 5.1 s
   measured. sssd's defaults give up after 1 s per server and 3 s per operation, so the SRV lookup
   for the site's DCs failed and the domain went offline. Logons still worked (Kerberos found
   br-dc01), but new users and groups could not be looked up. The DNS timeouts now exceed
   resolved's failover (7 s, 8 s, 12 s), and the drill passes with sssd online.
