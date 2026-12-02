"""Unit tests for scripts/hardening/cis_baseline.py: which CIS findings become GPO registry values."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "hardening"))
import cis_baseline as cb  # noqa: E402


def row(id_, name="Setting", op="=", value="1", item="Item", path="HKLM:\\Software\\Policies\\X", method="Registry"):
    return {"ID": id_, "Name": name, "Method": method, "Operator": op, "RecommendedValue": value,
            "RegistryItem": item, "RegistryPath": path}


class BaselineTest(unittest.TestCase):
    def test_operators(self):
        rows = [row("1", op="="), row("2", op=">=", item="B"), row("3", op="=|0", item="C"),
                row("4", op="notcontains", item="D"), row("5", op="!=", value="", item="E"), row("6", op="<=!0", item="F")]
        self.assertEqual([v["id"] for v in cb.baseline(rows, [], "member", {})], ["1", "2", "6"])

    def test_override_and_types(self):
        rows = [row("5", op="!=", value="", item="LegalNoticeText"), row("7", value="a;b", item="Machine"),
                row("8", value="0", item="AutoAdminLogon"), row("9", value="Block", item="ShellSmartScreenLevel")]
        out = {v["id"]: v for v in cb.baseline(rows, [], "member", {"5": "Authorised use only"})}
        self.assertEqual(out["5"]["value"], "Authorised use only")
        self.assertEqual((out["7"]["type"], out["7"]["value"]), ("MultiString", ["a", "b"]))
        self.assertEqual((out["8"]["type"], out["8"]["value"]), ("String", "0"))
        self.assertEqual(out["9"]["type"], "String")
        self.assertEqual(cb.reg_value("X", "2147483640"), ("DWord", 2147483640))

    def test_profiles(self):
        rows = [row("1", name="LDAP signing (DC only)", item="A"), row("2", name="Pipes (MS only)", item="B"),
                row("3", name="Credential Guard (DC)", item="C"), row("4", name="Credential Guard (Member)", item="D"),
                row("5", name="Everyone", item="E")]
        self.assertEqual([v["id"] for v in cb.baseline(rows, [], "dc", {})], ["1", "3", "5"])
        self.assertEqual([v["id"] for v in cb.baseline(rows, [], "member", {})], ["2", "4", "5"])
        self.assertEqual([v["id"] for v in cb.baseline(rows, [], "client", {})], ["5"])

    def test_exceptions_scoped(self):
        rows = [row("1", item="A"), row("2", item="B"), row("3", item="C")]
        exc = [{"ids": ["1"], "scope": "client"}, {"ids": ["2"], "scope": "servers"}, {"ids": [3], "scope": "all"}]
        self.assertEqual([v["id"] for v in cb.baseline(rows, exc, "client", {})], ["2"])
        self.assertEqual([v["id"] for v in cb.baseline(rows, exc, "dc", {})], ["1"])

    def test_host_exceptions_stay_in_the_gpo(self):
        # A named-host deviation is written by an override GPO; the tier GPO keeps the CIS value.
        rows = [row("1", item="A"), row("2", item="B")]
        exc = [{"ids": ["1"], "scope": "member", "hosts": ["hq-fs01"]}]
        self.assertEqual([v["id"] for v in cb.baseline(rows, exc, "member", {})], ["1", "2"])

    def test_non_registry_hkcu_and_duplicates(self):
        rows = [row("1", method="accesschk"), row("2", path="HKCU:\\Software\\X"), row("3", item="A"), row("4", item="A")]
        out = cb.baseline(rows, [], "member", {})
        self.assertEqual([v["id"] for v in out], ["3"])
        self.assertEqual(out[0]["key"], "HKLM\\Software\\Policies\\X")

    def test_key_normalised(self):
        out = cb.baseline([row("1", path="HKLM:\\\\SOFTWARE\\X")], [], "client", {})
        self.assertEqual(out[0]["key"], "HKLM\\SOFTWARE\\X")

    def test_registry_list(self):
        rows = [row("1", item="aaa", method="RegistryList", path="HKLM:\\K"), row("2", item="bbb", method="RegistryList", path="HKLM:\\K"),
                row("3", item="Flag", path="HKLM:\\K")]
        out = cb.baseline(rows, [], "client", {})
        self.assertEqual([(v["name"], v["value"]) for v in out], [("1", "{aaa}"), ("2", "{bbb}"), ("Flag", 1)])

    def test_removed(self):
        rows = [row("1", item="A"), row("2", item="B")]
        self.assertEqual([v["id"] for v in cb.removed(rows, [{"ids": ["2"]}], "member", {})], ["2"])
        self.assertEqual(cb.removed(rows, [], "member", {}), [])


if __name__ == "__main__":
    unittest.main()
