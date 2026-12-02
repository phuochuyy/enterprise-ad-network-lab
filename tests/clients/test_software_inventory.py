"""Software inventory (#40): classification and the report, plus the catalogue in group_vars.
Pure logic, no lab (CI: python-unit)."""
import os
import re
import sys
import unittest

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "scripts", "clients"))
import software_inventory as si  # noqa: E402

CAT = {
    "catalog": [{"id": "7zip.7zip", "name": "7-Zip", "purpose": "archives", "display": "^7-Zip "},
                {"id": "Google.Chrome", "name": "Google Chrome", "purpose": "browser", "display": "^Google Chrome$"}],
    "retired": [{"id": "Mozilla.Firefox", "name": "Firefox", "purpose": "old browser", "display": "^Mozilla Firefox"}],
    "baseline": ["^Microsoft Edge", "^QEMU guest agent$"],
}
INV = {"os": "Microsoft Windows 11 Enterprise", "build": "26100.9974", "collected": "2026-12-03T00:00:00Z",
       "software": [{"name": "7-Zip 24.09 (x64)", "version": "24.09", "publisher": "Igor Pavlov"},
                    {"name": "Microsoft Edge", "version": "142.0", "publisher": "Microsoft"},
                    {"name": "Mozilla Firefox (x64 en-US)", "version": "140.0", "publisher": "Mozilla"},
                    {"name": "Some | Game", "version": "", "publisher": ""},
                    {"name": "Google Chrome", "version": "143.0", "publisher": "Google", "scope": "user u.sales01"}]}


class ClassifyTest(unittest.TestCase):
    def test_statuses(self):
        c = lambda n: si.classify(n, CAT["catalog"], CAT["retired"], CAT["baseline"])  # noqa: E731
        self.assertEqual(c("7-Zip 24.09 (x64)"), "catalogue")
        self.assertEqual(c("Mozilla Firefox (x64 en-US)"), "retired")
        self.assertEqual(c("Microsoft Edge WebView2 Runtime"), "baseline")
        self.assertEqual(c("Google Chrome Beta"), "unapproved")  # anchored: not the approved one
        self.assertEqual(c("Some Game"), "unapproved")

    def test_summary(self):
        s = si.summarize(INV, CAT)
        # Chrome only installed for one user: the PC is still missing the approved, machine-wide one.
        self.assertEqual(s["versions"], {"7-Zip": "24.09", "Google Chrome": None})
        self.assertEqual(s["retired"], ["Mozilla Firefox (x64 en-US)"])
        self.assertEqual(s["unapproved"], ["Some | Game"])
        self.assertEqual(s["rows"][0]["status"], "unapproved")  # the findings first

    def test_render(self):
        md = si.render({"br-cl01": (INV, si.summarize(INV, CAT))}, CAT, "now")
        self.assertIn("❌ missing", md)
        self.assertIn("✅ 24.09", md)
        self.assertIn("⚠️ Some / Game", md)  # a pipe would break the table
        self.assertIn("| user u.sales01 | catalogue |", md)
        for line in md.splitlines():
            if line.startswith("|"):
                self.assertNotIn("||", line.replace(" ", ""), line)  # no empty cells (markdownlint)


class CatalogueTest(unittest.TestCase):
    def test_group_vars(self):
        with open(os.path.join(ROOT, "ansible", "inventory", "group_vars", "workstations.yml")) as fh:
            gv = yaml.safe_load(fh)
        ids = [p["id"] for p in gv["software_catalog"] + gv["software_retired"]]
        self.assertEqual(len(ids), len(set(ids)), "a package is both approved and retired, or listed twice")
        for p in gv["software_catalog"] + gv["software_retired"]:
            self.assertEqual(set(p), {"id", "name", "purpose", "display"}, p)
            self.assertRegex(p["id"], r"^[\w-]+(\.[\w.+-]+)+$")
            re.compile(p["display"])
        for b in gv["software_baseline"]:
            re.compile(b)


if __name__ == "__main__":
    unittest.main()
