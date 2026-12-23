"""Health check: synthetic Packages folders, no sim and no PyGObject needed."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import core, health  # noqa: E402


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def read(path):
    with open(path) as fh:
        return fh.read()


def package(root, files=("SimObjects/Airplanes/A/model/a.bin",), layout=True, manifest=None):
    write(os.path.join(root, "manifest.json"), json.dumps(manifest or {"title": os.path.basename(root)}))
    for f in files:
        write(os.path.join(root, f), "data")
    if layout:
        core.write_layout(root)
    return root


def aircraft(root, folder):
    package(root, files=(f"SimObjects/Airplanes/{folder}/aircraft.cfg",))
    write(os.path.join(root, "SimObjects/Airplanes", folder, "aircraft.cfg"), "[VERSION]\nmajor = 1\n")
    core.write_layout(root)
    return root


def livery_pack(root, folder):
    cfg = f"SimObjects/Airplanes/{folder}/liveries/me/red/livery.cfg"
    package(root, files=(cfg,), manifest={"title": "Red", "content_type": "LIVERY"})
    write(os.path.join(root, cfg), '[GENERAL]\nname = "Red"\n')
    core.write_layout(root)
    return root


class HealthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.packages = os.path.join(self.tmp, "Packages")
        self.c = os.path.join(self.packages, "Community")
        self.c24 = os.path.join(self.packages, "Community2024")
        os.makedirs(self.c)
        os.makedirs(self.c24)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def kinds(self, **kw):
        return sorted(p.kind for p in health.check(self.c, **kw))

    def test_clean_folders_are_all_good(self):
        aircraft(os.path.join(self.c, "my-aircraft"), "My_Plane")
        livery_pack(os.path.join(self.c24, "my-livery"), "My_Plane")
        livery_pack(os.path.join(self.c, "stock-livery"), "Asobo_C172SP_AS1000")
        write(os.path.join(self.c, "my-aircraft", "README.txt"))      # docs needn't be listed
        write(os.path.join(self.c, "my-aircraft", "Docs", "manual.pdf"))
        self.assertEqual(health.check(self.c), [])

    def test_layout_case_differences_are_fine(self):
        pkg = package(os.path.join(self.c, "case"), files=("ContentInfo/case/Thumbnail.JPG",))
        lay = json.loads(read(os.path.join(pkg, "layout.json")))
        lay["content"][0]["path"] = "contentinfo/case/thumbnail.jpg"
        write(os.path.join(pkg, "layout.json"), json.dumps(lay))
        self.assertEqual(health.check(self.c), [])

    def test_nested_package_moves_up_and_back(self):
        inner = package(os.path.join(self.c24, "download-v1", "real-pkg"))
        write(os.path.join(self.c24, "download-v1", "sub", ".keep-empty-dir", "x"))
        os.remove(os.path.join(self.c24, "download-v1", "sub", ".keep-empty-dir", "x"))
        probs = health.check(self.c)
        self.assertEqual([p.kind for p in probs], ["nested"])
        self.assertEqual(probs[0].packages, ["real-pkg"])
        self.assertEqual(probs[0].fix_label, "Move Up")
        undo = probs[0].fix()
        self.assertTrue(os.path.isfile(os.path.join(self.c24, "real-pkg", "manifest.json")))
        self.assertFalse(os.path.exists(os.path.join(self.c24, "download-v1")))
        self.assertEqual(health.check(self.c), [])
        undo()
        self.assertTrue(os.path.isfile(os.path.join(inner, "manifest.json")))
        self.assertTrue(os.path.isdir(os.path.join(self.c24, "download-v1", "sub", ".keep-empty-dir")))
        self.assertFalse(os.path.exists(os.path.join(self.c24, "real-pkg")))

    def test_nested_same_name_and_two_deep(self):
        package(os.path.join(self.c, "pkg", "pkg"))
        package(os.path.join(self.c, "zip", "inner", "deep-pkg"))
        write(os.path.join(self.c, "zip", "README.txt"))
        probs = health.check(self.c)
        self.assertEqual([p.kind for p in probs], ["nested", "nested"])
        for p in probs:
            p.fix()
        self.assertTrue(os.path.isfile(os.path.join(self.c, "pkg", "manifest.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.c, "deep-pkg", "manifest.json")))
        # the readme stays behind, now as a folder that isn't an add-on
        self.assertEqual(self.kinds(), ["not-package"])
        self.assertFalse([n for n in os.listdir(self.c) if n.startswith(".")])

    def test_nested_with_name_clash_has_no_fix(self):
        package(os.path.join(self.c, "taken"))
        package(os.path.join(self.c, "download", "taken"))
        (p,) = health.check(self.c)
        self.assertEqual(p.kind, "nested")
        self.assertEqual(p.fix_label, "")
        self.assertIn("already installed", p.detail)

    def test_layout_missing_broken_and_out_of_date(self):
        package(os.path.join(self.c, "none"), layout=False)
        broken = package(os.path.join(self.c, "broken"))
        write(os.path.join(broken, "layout.json"), "{not json")
        stale = package(os.path.join(self.c, "stale"))
        write(os.path.join(stale, "SimObjects/Airplanes/A/model/new.bin"))
        os.remove(os.path.join(stale, "SimObjects/Airplanes/A/model/a.bin"))
        probs = health.check(self.c)
        self.assertEqual([p.kind for p in probs], ["layout"] * 3)
        titles = " ".join(p.title for p in probs)
        self.assertIn("broken: broken file list", titles)
        self.assertIn("none: no file list", titles)
        st = next(p for p in probs if p.packages == ["stale"])
        self.assertIn("1 file that is missing", st.detail)
        self.assertIn("leaves out 1 file", st.detail)
        before = read(os.path.join(stale, "layout.json"))
        undo = st.fix()
        self.assertEqual(health.layout_issues(stale), ([], [], []))
        undo()
        self.assertEqual(read(os.path.join(stale, "layout.json")), before)
        undo_none = next(p for p in probs if p.packages == ["none"]).fix()
        self.assertTrue(os.path.isfile(os.path.join(self.c, "none", "layout.json")))
        undo_none()
        self.assertFalse(os.path.exists(os.path.join(self.c, "none", "layout.json")))

    def test_wrong_size(self):
        pkg = package(os.path.join(self.c, "sized"))
        write(os.path.join(pkg, "SimObjects/Airplanes/A/model/a.bin"), "longer data")
        (p,) = health.check(self.c)
        self.assertIn("wrong size for 1 file", p.detail)

    def test_livery_without_aircraft(self):
        livery_pack(os.path.join(self.c, "orphan"), "Someone_Jet")
        (p,) = health.check(self.c)
        self.assertEqual(p.kind, "no-aircraft")
        self.assertEqual(p.fix_label, "")
        self.assertIn("“Someone Jet”", p.detail)
        # the aircraft as a Store / Content Manager download counts
        os.makedirs(os.path.join(self.packages, "Official2024", "OneStore", "x-jet", "SimObjects",
                                 "Airplanes", "Someone_Jet"))
        self.assertEqual(health.check(self.c), [])

    def test_livery_for_switched_off_aircraft(self):
        livery_pack(os.path.join(self.c, "red"), "Off_A330")     # even with a stock-like name
        off = aircraft(os.path.join(self.c24 + "-disabled", "off-plane"), "Off_A330")
        (p,) = health.check(self.c)
        self.assertEqual(p.kind, "aircraft-off")
        undo = p.fix()
        self.assertTrue(os.path.isdir(os.path.join(self.c24, "off-plane")))
        self.assertEqual(health.check(self.c), [])
        undo()
        self.assertTrue(os.path.isdir(off))

    def test_empty_and_stray_folders(self):
        os.makedirs(os.path.join(self.c, "empty", "sub"))
        write(os.path.join(self.c24, "stray", "readme.txt"))
        os.makedirs(os.path.join(self.c, ".hidden"))
        probs = health.check(self.c)
        self.assertEqual(sorted(p.kind for p in probs), ["empty", "not-package"])
        stray = next(p for p in probs if p.kind == "not-package")
        self.assertTrue(stray.confirm)
        r = stray.fix()
        self.assertIsInstance(r, core.Removal)
        self.assertFalse(os.path.exists(os.path.join(self.c24, "stray")))
        r.undo()
        self.assertTrue(os.path.isfile(os.path.join(self.c24, "stray", "readme.txt")))

    def test_leftovers(self):
        work = os.path.join(self.packages, ".mlm-work", "work-old")
        write(os.path.join(work, "src", "a.bin"))
        old = time.time() - 2 * health.WORK_GRACE
        os.utime(work, (old, old))
        write(os.path.join(self.packages, ".mlm-work", "work-now", "a.bin"))   # an install running
        held = os.path.join(core.held_dir(self.c), "r-1", "gone")
        pending = os.path.join(core.held_dir(self.c), "r-2", "undoable")
        write(os.path.join(held, "f"))
        write(os.path.join(pending, "f"))
        (p,) = health.check(self.c, keep=[pending])
        self.assertEqual(p.kind, "leftovers")
        self.assertEqual(sorted(p.packages), ["r-1", "work-old"])
        trashed = []
        with mock.patch.object(core, "trash", side_effect=lambda x: (trashed.append(x), shutil.rmtree(x))):
            self.assertIsNone(p.fix())
        self.assertEqual(sorted(os.path.basename(t) for t in trashed), ["gone", "work-old"])
        self.assertFalse(os.path.exists(os.path.dirname(held)))
        self.assertTrue(os.path.exists(pending))
        self.assertEqual(health.check(self.c, keep=[pending]), [])


if __name__ == "__main__":
    unittest.main()
