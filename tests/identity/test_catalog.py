"""The joiner/leaver catalog (scripts/identity/job-roles.json, #44) must name only groups, sites and
OUs that the inventory builds: a typo there would create users in no group, or fail at the
first onboarding. Pure file checks, no lab needed (CI: python-unit)."""
import json
import os
import unittest

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
INV = os.path.join(ROOT, "ansible", "inventory", "group_vars")


def load_yaml(name: str) -> dict:
    with open(os.path.join(INV, name)) as fh:
        return yaml.safe_load(fh)


class CatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "scripts", "identity", "job-roles.json")) as fh:
            cls.cat = json.load(fh)
        cls.all = load_yaml("all.yml")
        cls.dcs = load_yaml("domain_controllers.yml")
        cls.ous = {f"OU={o['name']},{o['path']}" for o in cls.dcs["ad_ous"]}

    def test_domain(self):
        domain = self.all["ad_domain"]
        self.assertEqual(self.cat["upn_suffix"], domain)
        self.assertEqual(self.cat["domain_dn"], ",".join(f"DC={p}" for p in domain.split(".")))

    def test_sites_match_the_site_groups(self):
        inv = {k: v["name"] for k, v in self.all["ad_site_groups"].items()}
        self.assertEqual({k: v["group"] for k, v in self.cat["sites"].items()}, inv)

    def test_site_ous_exist(self):
        for site, d in self.cat["sites"].items():
            self.assertIn(d["ou"], self.ous, site)
        self.assertIn(self.cat["leavers_ou"], self.ous)

    def test_role_groups_exist(self):
        known = {g["name"] for g in self.all["ad_role_groups"]}
        for role, d in self.cat["roles"].items():
            self.assertTrue(d["groups"], role)
            self.assertLessEqual(set(d["groups"]), known, role)

    def test_admin_group_is_privileged(self):
        # A role that grants admin rights must ask for an approver (-ApprovedBy).
        for role, d in self.cat["roles"].items():
            if any("Admin" in g for g in d["groups"]):
                self.assertTrue(d.get("privileged"), role)


if __name__ == "__main__":
    unittest.main()
