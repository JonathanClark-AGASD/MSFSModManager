import _sandbox  # noqa: F401
import math
import os
import random
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import controllers as k  # noqa: E402


def rec(curves, seconds=20, rate=100, presses=()):
    """A Recording from {axis: function of time}: only changes are reported, as the kernel does."""
    r = k.Recording(list(curves), {c: f(0) for c, f in curves.items()}, {}, list(presses), seconds)
    for c, f in curves.items():
        last = f(0)
        for i in range(1, int(seconds * rate)):
            v = f(i / rate)
            if v != last:
                r.moves.setdefault(c, []).append((i / rate, v))
                last = v
    return r


def sweep(t):
    """Still for 3 seconds, then slowly from 0 to 100 and back, twice."""
    return 0 if t < 3 else 50 - 50 * math.cos((t - 3) * 2 * math.pi / 8.5)


def by_title(found):
    return {f.title: f for f in found}


class HandsOff(unittest.TestCase):
    def one(self, code, f):
        return k.hands_off(rec({code: f}))[0]

    def test_healthy(self):
        self.assertEqual(self.one(0, lambda t: 50.2).level, "ok")
        self.assertEqual(self.one(2, lambda t: 100).level, "ok")            # a lever at its end
        self.assertEqual(self.one(2, lambda t: 63).level, "ok")             # a lever anywhere
        self.assertEqual(self.one(0, lambda t: 0.3).level, "ok")            # toe brakes report X and Y

    def test_drift(self):
        small, big = self.one(4, lambda t: 46), self.one(4, lambda t: 29)
        self.assertEqual((small.level, big.level), ("warn", "bad"))
        self.assertIn("dead zone of about 10%", small.text)
        self.assertIn("too much for a dead zone", big.text)

    def test_flicker_and_wander(self):
        rnd = random.Random(1)
        self.assertIn("flickers", self.one(4, lambda t: 50 + rnd.uniform(-1.4, 1.4)).text)
        creep = self.one(4, lambda t: 50 + t / 5)
        self.assertIn("wandered", creep.text)
        self.assertNotEqual(creep.level, "ok")

    def test_dead_zone(self):
        self.assertEqual(k.dead_zone(47.2, 50), 10)     # the maintainer's yoke with its workaround
        self.assertEqual(k.dead_zone(49.9, 50.1), 5)
        self.assertIsNone(k.dead_zone(30, 50))


class OneControl(unittest.TestCase):
    def test_healthy(self):
        got = k.one_control(rec({2: sweep, 0: lambda t: 50, 4: lambda t: 49.9}))
        self.assertEqual([f.level for f in got], ["ok", "ok"])
        self.assertIn("reaches both ends", got[0].text)

    def test_short_travel(self):
        self.assertIn("didn't reach 0% and 100%", k.one_control(rec({2: lambda t: 10 + 0.8 * sweep(t)}))[0].text)

    def test_shared_wiring(self):
        """The TCA Boeing yoke: a throttle drags the mini-stick along."""
        f = by_title(k.one_control(rec({2: sweep, 4: lambda t: 72 - 0.42 * sweep(t)})))["Axis RY moved too"]
        self.assertEqual(f.level, "bad")
        self.assertIn("smoothly", f.text)
        self.assertIn("92 to 100%", f.text)

    def test_loose_contact_elsewhere(self):
        rnd = random.Random(2)
        f = by_title(k.one_control(rec({2: sweep, 5: lambda t: 50 if t < 3 else rnd.uniform(35, 65)})))["Axis RZ moved too"]
        self.assertIn("loose contact", f.text)

    def test_unsteady_before_is_not_called_quiet(self):
        rnd = random.Random(3)
        got = by_title(k.one_control(rec({2: sweep, 5: lambda t: rnd.uniform(45, 55)})))
        self.assertIn("Axis RZ was already unsteady", got)
        self.assertNotIn("The other axes stayed put", got)

    def test_two_controls_moved_in_turn(self):
        got = by_title(k.one_control(rec({2: lambda t: sweep(t - 4), 5: lambda t: 90 if t < 2 else 10})))
        self.assertIn("Axis RZ was moved first", got)

    def test_other_direction_of_the_stick_is_no_fault(self):
        f = by_title(k.one_control(rec({0: sweep, 1: lambda t: 50 if t < 3 else 50 + 5 * math.sin(t)})))["Axis Y moved too"]
        self.assertEqual(f.level, "info")

    def test_dropouts(self):
        f = k.one_control(rec({2: lambda t: 0 if 9 < t < 9.05 or 13 < t < 13.05 else sweep(t)}))[0]
        self.assertEqual(f.level, "bad")
        self.assertIn("2 times", f.text)

    def test_worn_spot(self):
        def worn(t):
            v = sweep(t)
            return v if v < 40 or v > 52 else 40
        self.assertIn("skips 40% to 52%", k.one_control(rec({2: worn}))[0].text)

    def test_nothing_moved(self):
        self.assertEqual(k.one_control(rec({0: lambda t: 50}))[0].level, "info")
        self.assertEqual(k.one_control(k.Recording(seconds=5))[0].level, "info")


class Buttons(unittest.TestCase):
    def test_bounce(self):
        got = k.buttons(k.Recording(presses=[(1, 3, True), (1.2, 3, False), (1.23, 3, True), (1.3, 3, False),
                                             (2, 4, True), (2.1, 4, False), (2.6, 4, True), (2.7, 4, False)]))
        self.assertEqual([(f.level, f.title) for f in got], [("bad", "Button 3"), ("ok", "1 button works")])

    def test_own_names(self):
        press = [(1, 3, True), (1.2, 3, False), (1.23, 3, True), (2, 4, True), (2.1, 4, False), (3, 4, True), (4, 5, True)]
        got = k.buttons(k.Recording(presses=press, names={"b3": "Gear up", "b4": "Flaps"}))
        self.assertEqual((got[0].title, got[1].text), ("Gear up (3)", "Flaps (4), 2×; 5"))

    def test_none(self):
        self.assertEqual(k.buttons(k.Recording())[0].level, "info")


FAKE = """
import json, sys, time
print(json.dumps({"axes": {"0": [0, -100, 100, 0, 0, 0], "16": [0, -1, 1, 0, 0, 0]}, "keys": [288, 289, 290], "down": [290]}), flush=True)
for i in range(60):
    time.sleep(0.01)
    print(json.dumps([[i / 100, 3, 0, i], [i / 100, 1, 289, i % 2], [i / 100, 1, 30, 1]]), flush=True)
sys.stdin.read()
"""


class Reading(unittest.TestCase):
    def until(self, ok):
        end = time.monotonic() + 10
        while not ok():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)

    def test_stream(self):
        r = k.Reader({"id": "event0", "name": "Fake"}, [sys.executable, "-I", "-c", FAKE])
        self.addCleanup(r.proc.stdout.close)
        self.addCleanup(r.close)
        self.until(lambda: r.ready)
        self.assertIn(3, r.snapshot()[1])                       # a switch that was on already
        r.record()
        self.until(lambda: r.snapshot()[0][0] == 79.5)
        got = r.stop()
        self.assertEqual(got.axes, [0])                         # a hat is not an axis to measure
        self.assertGreater(len(got.moves[0]), 10)
        self.assertEqual({n for _t, n, _d in got.presses}, {2})
        self.assertLessEqual(max(t for t, _v in got.moves[0]), got.seconds + 0.2)
        r.close()
        self.until(lambda: r.snapshot()[2])
        self.assertIsNotNone(r.proc.wait(5))

    def test_errors_are_explained(self):
        for command, says in ((["sh", "-c", "exit 127"], "Python 3"),
                              (["echo", '{"error": "permission"}'], "udev"), (["echo", '{"error": "gone"}'], "unplugged")):
            r = k.Reader({"id": "event0", "name": "Fake"}, command)
            self.until(lambda: r.snapshot()[2])
            self.assertIn(says, r.snapshot()[2])
            r.proc.wait()
            r.close()
            r.proc.stdout.close()

    def test_helper_runs(self):
        """Whatever is plugged in here, the helper starts and answers; an unknown device is refused."""
        self.assertIsInstance(k.controllers(), list)
        r = k.Reader({"id": "event99999", "name": "No such controller"})
        self.until(lambda: r.snapshot()[2])
        self.assertIn("unplugged", r.snapshot()[2])
        r.close()
        r.proc.wait()
        r.proc.stdout.close()


class AxisNames(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(k._names_file()):
            os.remove(k._names_file())

    def test_kept_per_controller(self):
        k.name_axis("Yoke", 4, "  Mini-stick\n up/down ")
        k.name_axis("Yoke", 2, "Right throttle")
        k.name_axis("Pedals", 4, "Left brake")
        self.assertEqual(k.axis_names("Yoke"), {2: "Right throttle", 4: "Mini-stick up/down"})
        k.name_axis("Yoke", "b7", "Gear up")
        self.assertEqual(k.axis_names("Yoke")["b7"], "Gear up")
        k.name_axis("Yoke", "b7", "")
        k.name_axis("Yoke", 4, " ")                             # empty: the standard name again
        self.assertEqual(k.axis_names("Yoke"), {2: "Right throttle"})
        self.assertEqual(k.axis_names("Pedals"), {4: "Left brake"})
        k.name_axis("Pedals", 4, "")
        self.assertEqual(k.axis_names("Pedals"), {})

    def test_used_in_results(self):
        r = rec({2: sweep, 4: lambda t: 72 - 0.42 * sweep(t), 0: lambda t: 50})
        r.names = {4: "Mini-stick", 0: "Roll"}
        got = by_title(k.one_control(r))
        self.assertIn("although you moved Axis Z.", got["Mini-stick (RY) moved too"].text)
        self.assertEqual(got["The other axes stayed put"].text, "Roll (X)")
        self.assertIn("Mini-stick (RY)", by_title(k.hands_off(r)))

    def test_damaged_file(self):
        bad = {"names": {"A": {"x": "n", "99": "n", "1": 5, "2": "ok", "b0": "n", "b1234": "n", "b12": "fine"}, "B": [], "": {"1": "n"}, "C": {"1": " "}}}
        self.assertEqual(k.clean_axis_names(bad), {"A": {2: "ok", "b12": "fine"}})
        for junk in (None, [], {"names": 3}):
            self.assertEqual(k.clean_axis_names(junk), {})


class Results(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(k._results_file()):
            os.remove(k._results_file())

    def test_save_and_delete(self):
        a = k.make_result("Yoke", "Hands Off", [k.Finding("bad", "Axis RY", "Rests at 29%.")])
        b = k.make_result("Pedals", "Buttons", [k.Finding("ok", "Fine", "")])
        k.save_result(a)
        k.save_result(b)
        self.assertEqual([r["controller"] for r in k.results()], ["Pedals", "Yoke"])
        self.assertEqual(k.results("Yoke"), [a])
        self.assertIn("✘ Axis RY: Rests at 29%.", k.as_text(a))
        k.delete_result(a)
        self.assertEqual(k.results("Yoke"), [])

    def test_damaged_file(self):
        good = {"controller": "Y", "test": "t", "when": "w", "findings": [{"level": "ok", "title": "a", "text": "b"}]}
        got = k.clean_results({"results": [3, {}, {**good, "findings": [{"level": "rm"}]}, good]})
        self.assertEqual(got, [good])
        self.assertEqual(k.clean_results([]), [])


if __name__ == "__main__":
    unittest.main()
