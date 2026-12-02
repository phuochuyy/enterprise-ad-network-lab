"""Unit tests for scripts/host/lab-mem.py: the pure budget / plan / summary logic.

Run: python3 -m unittest discover -s tests/host -v   (no lab, no API, no root needed)
"""
import importlib.util
import pathlib
import unittest

_SRC = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "host" / "lab-mem.py"
_spec = importlib.util.spec_from_file_location("lab_mem", _SRC)
lm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lm)

MEMINFO = "MemTotal:       24377528 kB\nMemFree: 3000000 kB\nMemAvailable:    4300000 kB\n"
SWAPS = ("Filename\tType\tSize\tUsed\tPriority\n"
         "/dev/dm-0 partition 8388604 3874212 -1\n"
         "/dev/zram0 partition 4194300 1000 100\n")
PSI = ("some avg10=1.50 avg60=0.40 avg300=0.10 total=682721\n"
       "full avg10=0.20 avg60=0.05 avg300=0.00 total=677539\n")


def vm_sample(ts, swap_used, vms, psi_full=0.0, pswpin=0):
    return {"ts": ts, "mem_total_mb": 23806, "mem_avail_mb": 4000, "swap_total_mb": 8191,
            "swap_used_mb": swap_used, "zram_mem_mb": 0, "ksm_saved_mb": 3000,
            "psi_some10": 1.0, "psi_full10": psi_full, "pswpin": pswpin, "pswpout": 0, "vms": vms}


class Parsing(unittest.TestCase):
    def test_meminfo(self):
        self.assertEqual(lm.parse_meminfo(MEMINFO)["MemTotal"], 24377528)

    def test_swaps_flags_zram(self):
        rows = lm.parse_swaps(SWAPS)
        self.assertEqual([r["zram"] for r in rows], [False, True])
        self.assertEqual(rows[0]["used_kb"], 3874212)

    def test_psi(self):
        psi = lm.parse_psi(PSI)
        self.assertEqual(psi["some"]["avg60"], 0.40)
        self.assertNotIn("total", psi["full"])

    def test_vmstat(self):
        self.assertEqual(lm.parse_vmstat("pswpin 10\npswpout 20\npgfault 5\n"),
                         {"pswpin": 10, "pswpout": 20})


class Budget(unittest.TestCase):
    def test_budget_half_of_disk_swap_plus_zram_credit(self):
        b = lm.budget(lm.parse_meminfo(MEMINFO), lm.parse_swaps(SWAPS), 2048, 0.5)
        # 23806 MB RAM - 2048 reserve + 50% of the 8191 MB disk swap; zram is not budgeted
        self.assertEqual(b["mem_total_mb"], 23806)
        self.assertEqual(b["disk_swap_mb"], 8191)
        # zram (4095 MB) adds what compression gains at a 2.0 ratio: half of its size
        self.assertEqual(b["zram_credit_mb"], 2047)
        self.assertEqual(b["budget_mb"], 23806 - 2048 + 4095 + 2047)
        no_zram = lm.budget(lm.parse_meminfo(MEMINFO), lm.parse_swaps(SWAPS)[:1], 2048, 0.5)
        self.assertEqual(no_zram["budget_mb"], 23806 - 2048 + 4095)

    def test_floor(self):
        self.assertEqual(lm.vm_floor_mb({"memory": "2048", "balloon": "0"}), 2048)  # off
        self.assertEqual(lm.vm_floor_mb({"memory": "2048"}), 2048)  # unset: min = max
        self.assertEqual(lm.vm_floor_mb({"memory": "2048", "balloon": "1024"}), 1024)
        self.assertEqual(lm.vm_floor_mb({"memory": "2048", "balloon": "2048"}), 2048)
        # A container (the emulated printers, #39): no balloon device, the floor is all of it.
        self.assertEqual(lm.vm_floor_mb({"memory": 128, "swap": 0, "hostname": "hq-prn01"}), 128)

    def test_plan_fits_and_refuses(self):
        bud = {"budget_mb": 5000, "mem_total_mb": 4000}
        want = {101: {"name": "fw", "memory": 1024, "balloon": 0},
                211: {"name": "fs", "memory": 2048, "balloon": 1024}}
        ok = lm.plan(want, {}, bud)
        self.assertTrue(ok["fits"])
        self.assertEqual((ok["alloc_mb"], ok["floor_mb"]), (3072, 2048))
        # A VM nobody manages (left running) still counts against the budget.
        over = lm.plan(want, {999: {"name": "x", "memory": 4096}}, bud)
        self.assertFalse(over["fits"])
        self.assertEqual(over["headroom_mb"], 5000 - 2048 - 4096)
        # Test probes that do not exist yet count at full size.
        probes = lm.plan(want, {}, bud, extra_mb=3584)
        self.assertEqual(probes["floor_mb"], 2048 + 3584)
        self.assertFalse(probes["fits"])


class Summary(unittest.TestCase):
    VMS1 = {"211": {"name": "hq-fs01", "maxmem_mb": 2048, "balloon_mb": 2048, "mem_mb": 1500}}
    VMS2 = {"211": {"name": "hq-fs01", "maxmem_mb": 2048, "balloon_mb": 1300, "mem_mb": 1200}}

    def test_pass(self):
        s = lm.summarize([vm_sample(0, 1000, self.VMS1), vm_sample(600, 3000, self.VMS2,
                                                                   pswpin=2560)])
        self.assertTrue(s["ok"])
        self.assertEqual(s["peak_swap_mb"], 3000)
        self.assertEqual(s["balloon_reclaimed_mb"], 748)
        self.assertEqual(s["swapin_mb"], 10)
        self.assertEqual(s["vms"]["211"]["peak_rss_mb"], 1500)
        self.assertIn("Verdict: **PASS**", lm.render(s, "t"))

    def test_swap_guardrail(self):
        s = lm.summarize([vm_sample(0, 4200, self.VMS1)])  # 51% of 8191 MB
        self.assertFalse(s["ok_swap"])
        self.assertFalse(s["ok"])

    def test_guardrail_counts_disk_swap_only(self):
        # 6 GB of swap in use of 12 GB total, but 3.5 GB of it in zram: disk 2.5/8 GB passes
        z = vm_sample(0, 6000, self.VMS1)
        z.update(swap_total_mb=12287, disk_swap_total_mb=8191, disk_swap_used_mb=2500)
        s = lm.summarize([z])
        self.assertTrue(s["ok_swap"])
        self.assertEqual(s["peak_disk_swap_mb"], 2500)
        z.update(disk_swap_used_mb=4200)  # 51% of the disk swap
        self.assertFalse(lm.summarize([z])["ok_swap"])

    def test_disk_swap_parsing(self):
        self.assertEqual(lm.disk_swap(lm.parse_swaps(SWAPS)),
                         {"disk_swap_total_mb": 8191, "disk_swap_used_mb": 3783})

    def test_psi_guardrail(self):
        self.assertFalse(lm.summarize([vm_sample(0, 0, self.VMS1, psi_full=12.0)])["ok"])

    def test_empty(self):
        with self.assertRaises(ValueError):
            lm.summarize([])

    def test_pressure(self):
        self.assertEqual(lm.classify_pressure(0.1, 5), "none")
        self.assertEqual(lm.classify_pressure(3.0, 0), "present")
        self.assertEqual(lm.classify_pressure(0.0, 500), "present")


if __name__ == "__main__":
    unittest.main()
