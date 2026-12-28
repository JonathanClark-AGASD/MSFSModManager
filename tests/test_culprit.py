"""Finding the add-on that breaks the sim: on made-up Community folders, with a pretend sim."""
import _sandbox  # noqa: F401
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import core, culprit as c  # noqa: E402


def state(n=20, needs=None, always=(), weight=None):
    order = [f"p{i}" for i in range(n)]
    return {"order": order, "needs": needs or {}, "weight": weight or dict.fromkeys(order, 1), "always": list(always),
            "answers": []}


def run(s, broken):
    """Answer every check with broken(on). Returns the last Step and how many checks it took."""
    for n in range(200):
        step = c.where(s)
        if step.kind in ("found", "other", "fine"):
            return step, n
        s = {**s, "answers": s["answers"] + [not broken(step.on)]}
    raise AssertionError("never ends")


class Search(unittest.TestCase):
    def test_every_single_culprit(self):
        for n in (1, 2, 3, 7, 20):
            for i in range(n):
                few, most = c.where(state(n)).left
                step, checks = run(state(n), lambda on: f"p{i}" in on)
                self.assertEqual((step.kind, step.culprits), ("found", [f"p{i}"]))
                self.assertLessEqual(checks, most)
                self.assertGreaterEqual(checks, few)

    def test_it_stays_short(self):
        _step, checks = run(state(127), lambda on: "p90" in on)
        self.assertLessEqual(checks, 9)

    def test_two_that_each_break_it(self):
        step, _ = run(state(), lambda on: "p3" in on or "p15" in on)
        self.assertEqual(sorted(step.culprits), ["p15", "p3"])

    def test_two_that_only_break_it_together(self):
        step, _ = run(state(), lambda on: {"p3", "p15"} <= on)
        self.assertEqual(step.culprits, ["p15"])

    def test_not_an_addon(self):
        step, checks = run(state(), lambda on: True)
        self.assertEqual((step.kind, checks), ("other", 1))

    def test_flight_after_an_update(self):
        new = {**state(), "update": "1.9.38.0"}
        self.assertEqual(c.where(new).kind, "none")
        self.assertEqual(len(c.where({**new, "answers": [True]}).on), 20)
        self.assertEqual(run(new, lambda on: False)[0].kind, "fine")
        self.assertEqual(run(new, lambda on: False)[1], 2)
        self.assertEqual(run(new, lambda on: True)[0].kind, "other")
        for i in range(20):
            few, most = c.where(new).left
            step, checks = run(new, lambda on: f"p{i}" in on)
            self.assertEqual((step.kind, step.culprits), ("found", [f"p{i}"]))
            self.assertLessEqual(checks, most)

    def test_kept_on(self):
        s = state(8, always=["x"])
        seen = []
        step, _ = run(s, lambda on: seen.append("x" in on) or "p5" in on)
        self.assertTrue(all(seen))
        self.assertEqual(step.culprits, ["p5"])

    def test_nothing_without_what_it_needs(self):
        rnd = random.Random(1)
        for _ in range(60):
            need = {f"p{i}": [f"p{rnd.randrange(i)}"] for i in range(1, 25) if rnd.random() < 0.6}
            bad = {f"p{rnd.randrange(25)}" for _ in range(rnd.choice((1, 1, 2)))}

            def broken(on):
                for k in on:
                    self.assertLessEqual(set(need.get(k, ())), on)
                return bool(bad & on)
            step, _ = run(state(25, need), broken)
            self.assertLessEqual(set(step.culprits), bad)
            self.assertFalse(bad & step.on)

    def test_suspicious_kinds_are_found_sooner(self):
        w = {f"p{i}": 4 if i < 30 else 1 for i in range(120)}
        self.assertLessEqual(max(run(state(120, weight=w), lambda on: f"p{i}" in on)[1] for i in range(30)), 8)

    def test_taking_an_answer_back(self):
        s = {**state(), "answers": [True, False, True]}
        self.assertNotEqual(c.where(s).on, c.where({**s, "answers": s["answers"][:-1]}).on)

    def test_order_survives_a_circle(self):
        self.assertEqual(sorted(c._in_order(["a", "b"], {"a": ["b"], "b": ["a"]})), ["a", "b"])


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.c = os.path.join(self.tmp, "Community")
        os.makedirs(self.c)
        self.running = False
        for p in (mock.patch.object(core, "community_path", lambda refresh=False: self.c),
                  mock.patch.object(core, "sim_running", lambda: self.running)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: os.path.exists(c._file()) and os.remove(c._file()))
        self.add("zz-plane", "AIRCRAFT", "Zed")
        self.add("aa-paint", "LIVERY", "Zed")
        self.add("lib", "SCENERY")
        self.add("airport", "SCENERY", deps=["lib"])
        self.add("tool", "MISC")
        self.add("was-off", "MISC", home="Community-disabled")
        self.add("only24", "MISC", home="Community2024")
        self.before = self.places()

    def add(self, name, kind, plane="", deps=(), home="Community"):
        d = os.path.join(self.tmp, home, name)
        os.makedirs(d)
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump({"title": name.title(), "content_type": kind, "dependencies": [{"name": n} for n in deps]}, fh)
        if plane:
            f = os.path.join(d, "SimObjects", "Airplanes", plane)
            if kind == "AIRCRAFT":
                os.makedirs(f)
                with open(os.path.join(f, "aircraft.cfg"), "w") as fh:
                    fh.write('[FLTSIM.0]\ntitle="Zed"\n')
                with open(os.path.join(f, "flight_model.cfg"), "w") as fh:
                    fh.write("[x]\n")
            else:
                f = os.path.join(f, "liveries", "me", "red")
                os.makedirs(f)
                with open(os.path.join(f, "livery.cfg"), "w") as fh:
                    fh.write('[GENERAL]\nname="Red"\n')

    def places(self):
        return {d: sorted(os.listdir(os.path.join(self.tmp, d))) for d in sorted(os.listdir(self.tmp))
                if os.listdir(os.path.join(self.tmp, d))}

    def on(self):
        return {c.key(p) for p in core.scan_packages() if p.enabled}

    def plan(self, keep=()):
        return c.plan(core.scan_packages(), core.scan_all(), keep)

    def test_plan(self):
        s = self.plan()
        self.assertEqual(s["needs"], {"aa-paint": ["zz-plane"], "airport": ["lib"]})
        self.assertLess(s["order"].index("lib"), s["order"].index("airport"))
        self.assertEqual(s["order"][-1], "aa-paint")
        self.assertIn("2024/only24", s["order"])
        self.assertNotIn("was-off", s["order"])
        self.assertEqual(self.plan(keep=["aa-paint"])["always"], ["aa-paint", "zz-plane"])
        self.assertEqual(self.places(), self.before)

    def test_whole_search_and_back(self):
        for bad in ("airport", "2024/only24", "aa-paint", "zz-plane"):
            c.start(self.plan())
            self.assertEqual(self.on(), set())
            while (step := c.where(c.load())).kind not in ("found", "other"):
                self.assertEqual(self.on(), step.on)
                c.answer(c.load(), bad not in self.on())
            self.assertEqual(step.culprits, [bad])
            c.finish(c.load(), step.culprits)
            self.assertIsNone(c.load())
            off = next(p for p in core.scan_packages() if c.key(p) == bad)
            self.assertFalse(off.enabled)
            core.set_enabled(off, True)
            self.assertEqual(self.places(), self.before)

    def test_stopping_any_time_puts_it_all_back(self):
        c.start(self.plan())
        c.answer(c.load(), True)
        self.assertNotEqual(self.places(), self.before)
        c.finish(c.load())
        self.assertEqual(self.places(), self.before)

    def test_sim_running(self):
        s = self.plan()
        self.running = True
        with self.assertRaises(c.SearchError):
            c.start(s)
        self.assertIsNone(c.load())
        self.running = False
        c.start(s)
        self.running = True
        for do in (lambda: c.answer(c.load(), True), lambda: c.finish(c.load())):
            with self.assertRaises(c.SearchError):
                do()
        self.assertEqual(c.load()["answers"], [])

    def test_a_failed_move_changes_nothing(self):
        s = self.plan()
        real, count = core.set_enabled, []

        def breaks(p, *a):
            count.append(p)
            if len(count) == 3:
                raise OSError("disk full")
            return real(p, *a)
        with mock.patch.object(core, "set_enabled", breaks), self.assertRaisesRegex(c.SearchError, "disk full"):
            c.start(s)
        self.assertEqual(self.places(), self.before)
        self.assertIsNone(c.load())
        c.start(s)
        now, count[:] = self.places(), []
        c_state = c.load()
        with mock.patch.object(core, "set_enabled", breaks), self.assertRaises(c.SearchError):
            c.finish(c_state)
        self.assertEqual((self.places(), c.load()), (now, c_state))

    def test_changes_from_outside(self):
        c.start(self.plan())
        self.add("new-one", "MISC")                                     # installed meanwhile: left alone
        shutil.rmtree(os.path.join(self.tmp, "Community-disabled", "tool"))       # removed meanwhile
        core.set_enabled(next(p for p in core.scan_packages() if p.name == "lib"), True)
        s = c.load()
        self.assertEqual([p.name for p in c.out_of_place(s, core.scan_packages(), c.where(s).on)], ["lib"])
        c.set_up(s)
        self.assertEqual(self.on(), {"new-one"})
        c.finish(s)
        self.assertEqual(self.on(), {"new-one", "airport", "lib", "zz-plane", "aa-paint", "2024/only24"})

    def test_other_community_folder(self):
        c.start(self.plan())
        s = c.load()
        self.c = os.path.join(self.tmp, "elsewhere", "Community")
        os.makedirs(self.c)
        self.assertFalse(c.ours(s))
        with self.assertRaises(c.SearchError):
            c.finish(s)

    def test_damaged_file(self):
        good = self.plan()
        for bad in ([], {}, {**good, "order": []}, {**good, "answers": ["x"]}, {**good, "weight": {}}, {**good, "needs": {"a": 1}}):
            c._save(bad)
            self.assertIsNone(c.load())
        c._save(good)
        self.assertEqual(c.load(), good)


if __name__ == "__main__":
    unittest.main()
