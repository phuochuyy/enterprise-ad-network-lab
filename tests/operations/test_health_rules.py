"""Weekly health check verdicts (#43): thresholds, group drift, accounts, contracts. Pure logic,
no lab (CI: python-unit). The baseline file is checked against the inventory as well."""
import datetime
import os
import sys
import unittest

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "scripts", "operations"))
import health_rules as r  # noqa: E402

D = datetime.date
TODAY = D(2026, 12, 3)


class RulesTest(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(r.higher_is_better(25, 20, 10), r.OK)
        self.assertEqual(r.higher_is_better(15, 20, 10), r.WARN)
        self.assertEqual(r.higher_is_better(9.9, 20, 10), r.FAIL)
        self.assertEqual(r.higher_is_better(-1, 30, 0), r.FAIL)  # an expired certificate
        self.assertEqual(r.lower_is_better(35, 35, 60), r.OK)
        self.assertEqual(r.lower_is_better(36, 35, 60), r.WARN)
        self.assertEqual(r.lower_is_better(61, 35, 60), r.FAIL)

    def test_worst(self):
        self.assertEqual(r.worst([r.OK, r.SKIP, r.WARN]), r.WARN)
        self.assertEqual(r.worst([r.OK, r.FAIL, r.WARN]), r.FAIL)
        self.assertEqual(r.worst([r.SKIP]), r.SKIP)
        self.assertEqual(r.worst([]), r.SKIP)

    def test_group_diff(self):
        self.assertEqual(r.group_diff(["b", "a"], ["a", "b"]), (r.OK, "a, b"))
        self.assertEqual(r.group_diff(["a", "eve"], ["a"])[0], r.FAIL)
        self.assertEqual(r.group_diff(["a"], ["a", "b"]), (r.WARN, "missing: b"))

    def test_accounts(self):
        self.assertTrue(r.stale(D(2026, 8, 1), D(2025, 1, 1), TODAY, 90))
        self.assertFalse(r.stale(D(2026, 11, 30), D(2025, 1, 1), TODAY, 90))
        self.assertFalse(r.stale(None, D(2026, 11, 1), TODAY, 90))  # new, never logged on: grace
        self.assertTrue(r.stale(None, D(2026, 1, 1), TODAY, 90))
        self.assertTrue(r.leaver_due(D(2026, 8, 1), TODAY, 90))
        self.assertFalse(r.leaver_due(D(2026, 11, 1), TODAY, 90))

    def test_contracts(self):
        c = lambda ren, notice, dec=None: r.contract(TODAY, ren, notice, 60, dec)  # noqa: E731
        self.assertEqual(c(D(2027, 12, 1), 90)[0], r.OK)
        self.assertEqual(c(D(2027, 2, 1), 45)[0], r.WARN)  # deadline 2026-12-18
        self.assertEqual(c(D(2026, 12, 20), 30)[0], r.FAIL)  # deadline 2026-11-20 passed, undecided
        self.assertEqual(c(D(2026, 12, 20), 30, "renew")[0], r.OK)  # decided and recorded
        self.assertEqual(c(D(2026, 11, 1), 30, "renew")[0], r.FAIL)  # expired, whatever was decided


class BaselineTest(unittest.TestCase):
    def test_files(self):
        with open(os.path.join(ROOT, "docs", "operations", "health-baseline.yml")) as fh:
            b = yaml.safe_load(fh)
        with open(os.path.join(ROOT, "ansible", "inventory", "group_vars", "domain_controllers.yml")) as fh:
            dcs = yaml.safe_load(fh)
        tier0 = dcs["ad_tier0"]
        self.assertEqual(sorted(b["privileged_groups"][tier0["group"]]), sorted(a["name"] for a in tier0["admins"]))
        self.assertIn(tier0["group"], b["privileged_groups"]["Domain Admins"])
        t = b["thresholds"]
        self.assertGreater(t["disk_free_pct"]["warn"], t["disk_free_pct"]["fail"])
        self.assertLess(t["days_since_patch"]["warn"], t["days_since_patch"]["fail"])
        self.assertNotIn("RidManager", b["dcdiag_tests"])  # RID master only (double hop)
        with open(os.path.join(ROOT, "docs", "operations", "contracts.yml")) as fh:
            for k in yaml.safe_load(fh)["contracts"]:
                self.assertIsInstance(k["renewal"], D, k["service"])
                self.assertGreaterEqual(k["notice_days"], 0)
                self.assertTrue(k["owner"] and k["support"] and k["sla"], k["service"])


if __name__ == "__main__":
    unittest.main()
