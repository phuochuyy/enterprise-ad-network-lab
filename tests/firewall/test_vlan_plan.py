"""The VLAN plan, checked without the lab (CI python-unit).

The HQ trunk (vmbr10) is shared with the companion repo hyperv-ha-dr-lab, whose storage and live
migration VLANs must stay unrouted (opnsense_reserved_vlans). Guest Wi-Fi (#41) first took VLAN 50
and 172.16.50.0/24 - the iSCSI-A fabric - and nothing caught it. These tests would have.
"""
import ipaddress
import os
import re
import unittest

import yaml

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
INV = os.path.join(REPO, "ansible", "inventory")
FIREWALLS = {"hq-fw01": "vmbr10", "br-fw01": "vmbr20"}  # firewall -> its site trunk


def load(path: str) -> dict:
    with open(os.path.join(REPO, path)) as fh:
        return yaml.safe_load(fh)


def vlans(fw: str) -> list:
    return [dict(v, net=ipaddress.ip_interface(f"{v['ip']}/{v['prefix']}").network)
            for v in load(f"ansible/inventory/host_vars/{fw}.yml")["opnsense_vlans"]]


class VlanPlan(unittest.TestCase):
    reserved = load("ansible/inventory/group_vars/firewalls.yml")["opnsense_reserved_vlans"]

    def test_tags_and_subnets_unique_per_firewall(self):
        for fw in FIREWALLS:
            vs = vlans(fw)
            tags = [v["tag"] for v in vs]
            self.assertEqual(len(tags), len(set(tags)), f"{fw}: duplicate tag")
            for i, a in enumerate(vs):
                for b in vs[i + 1:]:
                    self.assertFalse(a["net"].overlaps(b["net"]), f"{fw}: {a['name']} overlaps {b['name']}")

    def test_no_firewall_vlan_on_a_reserved_tag_or_subnet(self):
        for fw in FIREWALLS:
            site = load(f"ansible/inventory/host_vars/{fw}.yml")["opnsense_site"]
            for v in vlans(fw):
                for r in self.reserved:
                    if r["site"] != site:
                        continue
                    self.assertNotEqual(v["tag"], r["tag"], f"{fw} {v['name']} uses tag {r['tag']} ({r['owner']}: {r['use']})")
                    self.assertFalse(v["net"].overlaps(ipaddress.ip_network(r["subnet"])),
                                     f"{fw} {v['name']} {v['net']} overlaps {r['subnet']} ({r['owner']}: {r['use']})")

    def test_the_role_check_would_refuse_the_old_guest_vlan(self):
        """The same rule as roles/opnsense/tasks/vlan_plan.yml, on the plan #41 first shipped."""
        old = {"tag": 50, "net": ipaddress.ip_network("172.16.50.0/24")}
        hits = [r for r in self.reserved if r["site"] == "HQ"
                and (r["tag"] == old["tag"] or ipaddress.ip_network(r["subnet"]).overlaps(old["net"]))]
        self.assertTrue(hits)

    def test_architecture_table_matches(self):
        with open(os.path.join(REPO, "docs", "architecture.md")) as fh:
            rows = {(int(m[0]), m[1]) for m in re.findall(r"^\| (?:HQ|Branch) \| (\d+) \| [^|]+ \| ([0-9./]+) \|", fh.read(), re.M)}
        expected = {(v["tag"], str(v["net"])) for fw in FIREWALLS for v in vlans(fw)}
        expected |= {(r["tag"], r["subnet"]) for r in self.reserved}
        self.assertEqual(expected - rows, set(), "VLANs missing from the docs/architecture.md table")
        self.assertEqual(rows - expected, set(), "docs/architecture.md lists VLANs that no inventory has")

    def test_probes_sit_on_a_firewall_vlan(self):
        probes = load("tests/firewall/policy.yml")["probes"]
        by_trunk = {FIREWALLS[fw]: {v["tag"]: v for v in vlans(fw)} for fw in FIREWALLS}
        for name, p in probes.items():
            if p.get("bridge") not in by_trunk:
                continue  # the WAN probes
            v = by_trunk[p["bridge"]].get(p.get("vlan"))
            self.assertIsNotNone(v, f"probe {name}: VLAN {p.get('vlan')} is not a firewall VLAN on {p['bridge']}")
            self.assertEqual(p["gateway"], v["ip"], f"probe {name}: gateway is not the firewall's VLAN address")
            if p["ip"] != "dhcp":
                self.assertIn(ipaddress.ip_address(p["ip"]), v["net"], f"probe {name}: address outside VLAN {v['tag']}")


if __name__ == "__main__":
    unittest.main()
