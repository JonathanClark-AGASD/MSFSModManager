"""Throttle stops: the aircraft's file, setting stops from lever readings, saved calibrations."""
import _sandbox  # noqa: F401
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import core, throttles as t  # noqa: E402

AXIS = {"reverse_low": -1, "reverse_high": -0.95, "reverse_idle_low": -0.533, "reverse_idle_high": -0.433,
        "idle_low": -0.05, "idle_high": 0.03, "climb_low": 0.272144, "climb_high": 0.372144,
        "flex_mct_low": 0.623096, "flex_mct_high": 0.723096, "toga_low": 0.999219, "toga_high": 1}
TCA = {"reverse": 0, "reverse_idle": 26, "idle": 49.5, "climb": 66, "flex_mct": 83.5, "toga": 100}


def ini(axis=AXIS, upper=False):
    up = str.upper if upper else str
    lines = [f"[{up('throttle_common')}]", f"{up('reverse_on_axis')} = true", f"{up('toga_on_axis')} = true",
             "key_increment_normal = 0.050000", ""]
    for n in (1, 2):
        lines += [f"[{up('throttle_axis_')}{n}]"] + [f"{up(k)} = {v:.6f}" for k, v in axis.items()] + [""]
    return "\n".join(lines)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.put("flybywire-aircraft-a320-neo", ini())
        for p in (mock.patch.dict(os.environ, MLM_ROAMING=self.dir),
                  mock.patch.object(core, "sim_running", return_value=False)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: os.path.exists(t._saved_file()) and os.remove(t._saved_file()))

    def put(self, package, text):
        work = os.path.join(self.dir, "WASM", "MSFS2020", package, "work")
        os.makedirs(work)
        with open(os.path.join(work, t.FILE), "w") as fh:
            fh.write(text)
        return os.path.join(work, t.FILE)

    def text(self):
        with open(self.path) as fh:
            return fh.read()

    def taken(self, points=TCA):
        return {s: {"1": v, "2": v} for s, v in points.items()}


class File(Base):
    def test_read(self):
        self.put("other", "[throttle_common]\nreverse_on_axis = true\n")            # not a calibration
        s, = t.setups()
        self.assertEqual((s.name, s.engines), ("FlyByWire A32NX", ["1", "2"]))
        self.assertEqual(s.values["axes"]["1"], AXIS)
        self.assertEqual(t.problems(s.values), [])

    def test_only_known_values_change(self):
        s, = t.setups()
        new = t.calibration(s.values, self.taken({**TCA, "climb": 70}), True)
        t.write(s, new)
        self.assertEqual(t.setups()[0].values, new)
        self.assertIn("key_increment_normal = 0.050000", self.text())
        self.assertEqual(len(self.text().splitlines()), len(ini().splitlines()))
        old, = t.saved()
        self.assertEqual(old["values"], s.values)                                   # the one before is kept
        t.write(s, old["values"])                                                   # and can be put back
        self.assertEqual(t.setups()[0].values, s.values)

    def test_upper_case_keys(self):
        with open(self.path, "w") as fh:
            fh.write(ini(upper=True))
        s, = t.setups()
        t.write(s, t.calibration(s.values, self.taken(), False))
        self.assertIn("REVERSE_ON_AXIS = false", self.text())
        self.assertFalse(t.setups()[0].values["reverse_on_axis"])

    def test_refusals_leave_the_file_alone(self):
        s, = t.setups()
        good = t.calibration(s.values, self.taken(), True)
        with mock.patch.object(core, "sim_running", return_value=True), self.assertRaises(t.ThrottleError):
            t.write(s, good)
        with self.assertRaises(t.ThrottleError):
            t.write(s, {**good, "axes": {"1": good["axes"]["1"]}})
        flat = {**good, "axes": {n: {**a, "reverse_high": -1.0} for n, a in good["axes"].items()}}
        with self.assertRaises(t.ThrottleError):
            t.write(s, flat)
        self.assertEqual(self.text(), ini())
        self.assertEqual(t.saved(), [])

    def test_known_faults_are_named(self):
        with open(self.path, "w") as fh:
            fh.write(ini({**AXIS, "reverse_high": -1, "climb_low": 0.01}))
        got = t.problems(t.setups()[0].values)
        self.assertEqual(got[:2], ["Engine 1: Full reverse has no width, so the aircraft can miss it",
                                   "Engine 1: Idle and Climb overlap"])

    def test_damaged(self):
        for bad in ("", ini().replace("0.272144", "nan"), ini().replace("0.272144", "x"), ini().replace("climb_low", "q")):
            with open(self.path, "w") as fh:
                fh.write(bad)
            self.assertEqual(t.setups(), [])


class Stops(Base):
    def test_every_stop_has_width_and_none_overlap(self):
        old = t.setups()[0].values
        new = t.calibration(old, self.taken(), True)
        self.assertEqual(t.problems(new), [])
        a = new["axes"]["1"]
        self.assertEqual((a["reverse_low"], a["reverse_high"], a["toga_low"], a["toga_high"]), (-1, -0.95, 0.95, 1))
        self.assertEqual((a["climb_low"], a["climb_high"]), (0.27, 0.37))
        for s, v in TCA.items():
            self.assertEqual(t.where(new, "2", v), t.LABEL[s])
        self.assertEqual(t.where(new, "1", 58), "between Idle and Climb")

    def test_lever_that_reads_backwards(self):
        flipped = {s: 100 - v for s, v in TCA.items()}
        self.assertEqual(t.ranges(flipped), t.ranges(TCA))
        new = t.calibration(t.setups()[0].values, self.taken(flipped), True)
        self.assertEqual(t.where(new, "1", flipped["climb"], backwards=True), "Climb")

    def test_lever_that_stops_short_of_its_ends(self):
        got = t.ranges({**TCA, "reverse": 3, "toga": 96})
        self.assertEqual((got["reverse_low"], got["toga_high"]), (-1, 1))

    def test_close_stops_get_narrower(self):
        got = t.ranges({**TCA, "climb": 53.5})
        self.assertAlmostEqual(got["climb_low"] - got["idle_high"], 0.02, 5)
        self.assertGreater(got["idle_high"], got["idle_low"])

    def test_too_close_or_out_of_order(self):
        with self.assertRaisesRegex(t.ThrottleError, "Idle and Climb are too close"):
            t.ranges({**TCA, "climb": 51})
        with self.assertRaisesRegex(t.ThrottleError, "Climb should be further forward than Idle"):
            t.ranges({**TCA, "climb": 40})

    def test_without_reverse(self):
        old = t.setups()[0].values
        new = t.calibration(old, self.taken({"idle": 0, "climb": 50, "flex_mct": 75, "toga": 100}), False)
        a = new["axes"]["1"]
        self.assertEqual((a["idle_low"], a["idle_high"]), (-1, -0.95))
        self.assertEqual(a["reverse_low"], AXIS["reverse_low"])                      # unused, left as it was
        self.assertEqual(t.problems(new), [])
        mid = t.ranges({"idle": 50, "climb": 70, "flex_mct": 85, "toga": 100}, False)
        self.assertEqual(mid["idle_low"], -0.05)                                     # below idle belongs to reverse

    def test_steady(self):
        self.assertEqual(t.steady([50, 50.2, 50.1]), 50.1)
        self.assertIsNone(t.steady([50, 53]))
        self.assertIsNone(t.steady([]))


class Saved(Base):
    def test_one_per_name(self):
        v = t.setups()[0].values
        t.keep("a", "TCA", v)
        t.keep("a", " Echo\n", v)
        t.keep("b", "TCA", v)
        t.keep("a", "TCA", {**v, "reverse_on_axis": False})
        self.assertEqual([(s["package"], s["name"]) for s in t.saved()], [("a", "TCA"), ("b", "TCA"), ("a", "Echo")])
        self.assertFalse(t.saved("a")[0]["values"]["reverse_on_axis"])
        t.forget(t.saved()[0])
        self.assertEqual(len(t.saved()), 2)

    def test_damaged_list(self):
        v = t.setups()[0].values
        ok = {"package": "a", "name": "n", "when": "w", "values": v}
        for bad in ({**ok, "name": " "}, {**ok, "package": "../x"}, {**ok, "values": {}}, {**ok, "when": 3}, 7):
            self.assertEqual(t.clean_saved({"saved": [bad, ok]}), [ok])
        self.assertEqual(t.clean_saved([]), [])

    def test_backup_takes_the_one_in_use(self):
        got, = t.for_backup()
        self.assertTrue(got["name"].startswith("In use "))
        t.keep(got["package"], "TCA", got["values"])
        self.assertEqual([s["name"] for s in t.for_backup()], ["TCA"])


if __name__ == "__main__":
    unittest.main()
