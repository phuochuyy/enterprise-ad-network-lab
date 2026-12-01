"""Unit tests for the patch report and the gate-test verdict (no lab).
Run: python3 -m unittest discover -s tests/patching -v
"""
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = pathlib.Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


report, gate = load("report"), load("gate_test")


def rec(host, ring, status="ok", error="", dry=True, installed=(), dc=False, snap=""):
    return {"host": host, "ring": ring, "status": status, "error": error, "dry_run": dry, "run_id": "r1",
            "dc": dc, "snapshot": snap, "before": {"version": "20348.587", "boot": "2026-12-01T10:00:00"},
            "after": {"version": "20348.4000", "boot": "2026-12-01T11:00:00"}, "installed": list(installed),
            "duration_s": 125}


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.d.name) / "20261201-1500"
        self.dir.mkdir()

    def tearDown(self):
        self.d.cleanup()

    def put(self, *recs):
        for r in recs:
            (self.dir / f"{r['host']}.json").write_text(json.dumps(r))


class Report(Tmp):
    def test_order_and_content(self):
        self.put(rec("hq-dc01", "patch_ring_3_hq", dry=False, dc=True, installed=["2026-11 CU (KB1)"]),
                 rec("hq-lnx01", "patch_ring_1_pilot", dry=False, snap="prepatch-x"))
        md = report.render(self.dir)
        self.assertLess(md.index("hq-lnx01"), md.index("hq-dc01"))  # ring order, not file order
        self.assertIn("none (DC)", md)
        self.assertIn("**OK**", md)
        self.assertIn("- 2026-11 CU (KB1)", md)
        self.assertIn("| yes |", md)  # boot time changed

    def test_patch_order_within_a_ring(self):
        a = rec("hq-fs01", "patch_ring_3_hq")
        b = rec("hq-dc01", "patch_ring_3_hq")
        a["started"], b["started"] = 100, 200  # fs01 first, as in the inventory
        self.put(a, b)
        md = report.render(self.dir)
        self.assertLess(md.index("| hq-fs01"), md.index("| hq-dc01"))
        self.assertIn("went through the rollout (nothing installed)", md)

    def test_no_record_is_not_ok(self):
        self.assertIn("**NOT RUN**", report.render(self.dir))

    def test_failed(self):
        self.put(rec("br-dc01", "patch_ring_2_branch", status="failed", error="gate: replication"))
        self.assertIn("**FAILED**: the rollout stopped at br-dc01", report.render(self.dir))


class GateTest(Tmp):
    def verdict(self):
        with redirect_stdout(io.StringIO()):
            return gate.main(self.dir, "br-dc01")

    def test_proven(self):
        self.put(rec("hq-lnx01", "patch_ring_1_pilot"), rec("br-cl01", "patch_ring_1_pilot"),
                 rec("br-dc01", "patch_ring_2_branch", "failed", "injected gate failure on br-dc01"))
        self.assertEqual(self.verdict(), 0)

    def test_rollout_did_not_stop(self):
        self.put(rec("hq-lnx01", "patch_ring_1_pilot"), rec("br-cl01", "patch_ring_1_pilot"),
                 rec("br-dc01", "patch_ring_2_branch", "failed", "injected gate failure on br-dc01"),
                 rec("hq-fs01", "patch_ring_3_hq"))
        self.assertEqual(self.verdict(), 1)

    def test_wrong_failure_reason(self):
        self.put(rec("hq-lnx01", "patch_ring_1_pilot"), rec("br-cl01", "patch_ring_1_pilot"),
                 rec("br-dc01", "patch_ring_2_branch", "failed", "WinRM timeout"))
        self.assertEqual(self.verdict(), 1)

    def test_not_a_dry_run(self):
        self.put(rec("hq-lnx01", "patch_ring_1_pilot", installed=["x 1.0"]), rec("br-cl01", "patch_ring_1_pilot"),
                 rec("br-dc01", "patch_ring_2_branch", "failed", "injected gate failure on br-dc01"))
        self.assertEqual(self.verdict(), 1)


if __name__ == "__main__":
    unittest.main()
