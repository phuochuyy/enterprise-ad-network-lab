"""Unit tests for scripts/hardening/compliance_report.py: exception scoping and classification."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "hardening"))
import compliance_report as cr  # noqa: E402


def row(id_, result="Failed", sev="Medium", name=None):
    return {"ID": id_, "TestResult": result, "SeverityFinding": sev, "Name": name or f"setting {id_}", "Result": "x",
            "Recommended": "y"}


class ScopeTest(unittest.TestCase):
    def test_scopes(self):
        self.assertTrue(cr.applies({"scope": "all"}, "client"))
        self.assertTrue(cr.applies({}, "dc"))
        self.assertTrue(cr.applies({"scope": "servers"}, "dc"))
        self.assertTrue(cr.applies({"scope": "servers"}, "member"))
        self.assertFalse(cr.applies({"scope": "servers"}, "client"))
        self.assertFalse(cr.applies({"scope": "dc"}, "member"))
        self.assertTrue(cr.applies({"scope": "client"}, "client"))

    def test_hosts(self):
        exc = {"ids": ["5.2.1"], "scope": "member", "hosts": ["hq-fs01"]}  # the print server's spooler (#39)
        self.assertTrue(cr.applies(exc, "member", "hq-fs01"))
        self.assertFalse(cr.applies(exc, "member", "hq-hv01"))
        self.assertFalse(cr.applies(exc, "dc", "hq-fs01"))
        passed, accepted, open_, _ = cr.classify([row("5.2.1")], [exc], "member", host="hq-hv01")
        self.assertEqual((len(accepted), len(open_)), (0, 1))

    def test_not_hosts(self):
        # The spooler is "not installed" on every server but the print server, where a failing
        # 5.2.2 must not vanish as N/A: it is an accepted exception there (#39).
        na = [{"ids": ["5.2.2"], "scope": "servers", "not_hosts": ["hq-fs01"]}]
        exc = [{"ids": ["5.2.2"], "scope": "member", "hosts": ["hq-fs01"]}]
        self.assertTrue(cr.not_applicable(row("5.2.2"), "member", na, "hq-hv01"))
        self.assertFalse(cr.not_applicable(row("5.2.2"), "member", na, "hq-fs01"))
        _, accepted, open_, _ = cr.classify([row("5.2.2")], exc, "member", na, host="hq-fs01")
        self.assertEqual((len(accepted), len(open_)), (1, 0))

    def test_role(self):
        self.assertEqual(cr.host_role("hq-dc01", {"hq-dc01"}, {"br-cl01"}), "dc")
        self.assertEqual(cr.host_role("br-cl01", {"hq-dc01"}, {"br-cl01"}), "client")
        self.assertEqual(cr.host_role("hq-fs01", {"hq-dc01"}, {"br-cl01"}), "member")


class CellTest(unittest.TestCase):
    def test_cell(self):
        self.assertEqual(cr.cell(""), "-")
        self.assertEqual(cr.cell("a |  b\n c"), "a / b c")
        self.assertEqual(cr.cell("abcd efgh", 5), "abcd")


class ClassifyTest(unittest.TestCase):
    EXC = [{"ids": ["1.1"], "scope": "dc", "reason": "dc only"},
           {"ids": ["2.2", "3.3"], "scope": "all", "reason": "lab"}]

    def test_passed_accepted_open(self):
        rows = [row("1.1"), row("2.2"), row("4.4"), row("5.5", "Passed")]
        passed, accepted, open_, used = cr.classify(rows, self.EXC, "member")
        self.assertEqual([r["ID"] for r in passed], ["5.5"])
        self.assertEqual([r["ID"] for r, _ in accepted], ["2.2"])
        self.assertEqual(sorted(r["ID"] for r in open_), ["1.1", "4.4"])  # 1.1 is excepted on DCs only
        self.assertEqual(used, {1})

    def test_scope_dc(self):
        _, accepted, open_, used = cr.classify([row("1.1")], self.EXC, "dc")
        self.assertEqual(len(accepted), 1)
        self.assertEqual(open_, [])
        self.assertEqual(used, {0})

    def test_passed_never_excepted(self):
        _, accepted, _, used = cr.classify([row("2.2", "Passed")], self.EXC, "dc")
        self.assertEqual(accepted, [])
        self.assertEqual(used, set())

    def test_not_applicable(self):
        rows = [row("6.1", name="Access from the network (DC)"), row("6.2", name="Access from the network (Member)"),
                row("6.3", name="Log on as a service (Hyper-V)"), row("6.4")]
        na = [{"ids": ["6.3"], "scope": "client", "reason": "no Hyper-V"}]
        _, _, open_, _ = cr.classify(rows, [], "member", na)
        self.assertEqual(sorted(r["ID"] for r in open_), ["6.2", "6.3", "6.4"])
        _, _, open_, _ = cr.classify(rows, [], "dc", na)
        self.assertEqual(sorted(r["ID"] for r in open_), ["6.1", "6.3", "6.4"])
        _, _, open_, _ = cr.classify(rows, [], "client", na)
        self.assertEqual([r["ID"] for r in open_], ["6.4"])  # server role markers never apply to the client


if __name__ == "__main__":
    unittest.main()
