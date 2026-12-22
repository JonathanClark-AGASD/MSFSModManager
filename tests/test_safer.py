"""Safer installs: leaving scripts out, the missing-aircraft check, installer checks."""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from msfsmodmanager import core  # noqa: E402

BAT = "!ENABLE_INTERACTIVE_AUDIO.bat"


def toolbar_zip(path, extra=()):
    """The real case: a package whose only problem is a .bat that its layout.json lists."""
    layout = {"content": [{"path": "a.txt", "size": 5, "date": 1}, {"path": BAT, "size": 4, "date": 1}]}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("pushback/manifest.json", json.dumps({"title": "Pushback", "content_type": "MISC"}))
        zf.writestr("pushback/layout.json", json.dumps(layout))
        zf.writestr("pushback/a.txt", "hello")
        zf.writestr(f"pushback/{BAT}", "echo")
        for name in extra:
            zf.writestr(f"pushback/{name}", "MZ")


def livery_dir(root, pkg, aircraft, reg="N1"):
    base = os.path.join(root, pkg)
    d = os.path.join(base, "SimObjects", "Airplanes", aircraft, "liveries", pkg, reg)
    os.makedirs(d)
    with open(os.path.join(d, "livery.cfg"), "w") as fh:
        fh.write(f"[General]\nname = {reg}\natc_id = {reg}\n")
    with open(os.path.join(base, "manifest.json"), "w") as fh:
        json.dump({"title": pkg, "content_type": "LIVERY", "package_version": "1.0.0"}, fh)
    with open(os.path.join(base, "layout.json"), "w") as fh:
        json.dump({"content": []}, fh)
    return base


class LeaveOutTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = self._t.name
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self.log = []

    def tearDown(self):
        self._t.cleanup()

    def all_files(self, root):
        return {os.path.relpath(os.path.join(a, f), root) for a, _, fs in os.walk(root) for f in fs}

    def test_still_refused_by_default(self):
        z = os.path.join(self.d, "p.zip")
        toolbar_zip(z)
        with self.assertRaises(core.InstallError):
            core.install(z, community=self.community, log=self.log.append)
        self.assertEqual(os.listdir(self.community), [])

    def test_leave_out_scripts_from_an_archive(self):
        z = os.path.join(self.d, "p.zip")
        toolbar_zip(z)
        (pkg,) = core.install(z, community=self.community, log=self.log.append, leave_out=True)
        self.assertEqual(self.all_files(pkg), {"a.txt", "layout.json", "manifest.json"})
        with open(os.path.join(pkg, "layout.json")) as fh:
            listed = [e["path"] for e in json.load(fh)["content"]]
        self.assertEqual(listed, ["a.txt"])                   # layout rebuilt without the .bat
        self.assertEqual(core.layout_problems(pkg), [])
        self.assertTrue(any("Leaving out 1 script" in m for m in self.log))

    def test_original_folder_is_not_changed(self):
        z = os.path.join(self.d, "p.zip")
        toolbar_zip(z)
        src = os.path.join(self.d, "download")
        with zipfile.ZipFile(z) as zf:
            zf.extractall(src)
        before = self.all_files(src)
        stamp = os.path.getmtime(os.path.join(src, "pushback", BAT))
        (pkg,) = core.install(src, community=self.community, log=self.log.append, leave_out=True)
        self.assertEqual(self.all_files(src), before)
        self.assertEqual(os.path.getmtime(os.path.join(src, "pushback", BAT)), stamp)
        self.assertNotIn(BAT, self.all_files(pkg))

    def test_programs_and_nested_files_are_left_out_too(self):
        z = os.path.join(self.d, "p.zip")
        toolbar_zip(z, extra=["tools/Setup.EXE", "helper.dll"])
        (pkg,) = core.install(z, community=self.community, log=self.log.append, leave_out=True)
        self.assertEqual(self.all_files(pkg), {"a.txt", "layout.json", "manifest.json"})

    def test_decide_cancel_and_accept(self):
        z = os.path.join(self.d, "p.zip")
        toolbar_zip(z, extra=["setup.exe"])
        seen = []

        def no(review):
            seen.append(review)
            return False
        with self.assertRaises(core.InstallCancelled):
            core.install(z, community=self.community, log=self.log.append, decide=no)
        self.assertEqual(os.listdir(self.community), [])     # nothing placed, nothing staged
        self.assertEqual(seen[0].scripts, ["pushback/" + BAT])
        self.assertEqual(seen[0].programs, ["pushback/setup.exe"])
        (pkg,) = core.install(z, community=self.community, log=self.log.append, decide=lambda r: True)
        self.assertNotIn("setup.exe", self.all_files(pkg))

    def test_decide_not_asked_when_nothing_to_ask(self):
        z = os.path.join(self.d, "p.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("m/manifest.json", json.dumps({"title": "M", "content_type": "MISC"}))
            zf.writestr("m/layout.json", json.dumps({"content": []}))
            zf.writestr("m/a.txt", "x")
        core.install(z, community=self.community, log=self.log.append,
                     decide=lambda r: self.fail("asked for nothing"))

    def test_cli_flag(self):
        import subprocess
        z = os.path.join(self.d, "p.zip")
        toolbar_zip(z)
        env = dict(os.environ, XDG_DATA_HOME=os.path.join(self.d, "data"), HOME=self.d)
        cli = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "msfs-mod-manager")
        # no sim here: the CLI can't find Community, but the flag must be accepted and parsed
        r = subprocess.run([sys.executable, "-I", cli, "install", z, "--skip-scripts"],
                           capture_output=True, text=True, env=env)
        self.assertNotIn("unrecognized", r.stderr)
        self.assertNotIn("contains programs", r.stderr)


class MissingAircraftTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = self._t.name
        self.packages = os.path.join(self.d, "Packages")
        self.community = os.path.join(self.packages, "Community")
        os.makedirs(self.community)
        self.log = []

    def tearDown(self):
        self._t.cleanup()

    def aircraft_pkg(self, folder, name="the-jet", where=None):
        base = os.path.join(where or self.community, name)
        d = os.path.join(base, "SimObjects", "Airplanes", folder)
        os.makedirs(os.path.join(d, "presets"))
        with open(os.path.join(d, "aircraft.cfg"), "w") as fh:
            fh.write("[VERSION]\nmajor = 1\n")
        for f, body in (("manifest.json", json.dumps({"title": name, "content_type": "AIRCRAFT"})),
                        ("layout.json", json.dumps({"content": []}))):
            with open(os.path.join(base, f), "w") as fh:
                fh.write(body)
        return base

    def test_missing_off_and_present(self):
        src = os.path.join(self.d, "dl")
        os.makedirs(src)
        livery_dir(src, "pack-a", "ExampleJet")
        found = core.detect(src)
        got = core.missing_aircraft(found, self.community)
        self.assertEqual([(g[0], g[1], g[2]) for g in got], [("pack-a", "ExampleJet", "missing")])
        # installed but switched off (Community-disabled sits beside Community)
        off = self.aircraft_pkg("ExampleJet", where=os.path.join(self.packages, "Community-disabled"))
        got = core.missing_aircraft(found, self.community)
        self.assertEqual([(g[2], g[3]) for g in got], [("off", off)])
        # installed and on
        self.aircraft_pkg("ExampleJet")
        os.rename(off, off + "-x") if os.path.exists(off) else None
        import shutil
        shutil.rmtree(os.path.join(self.packages, "Community-disabled"), ignore_errors=True)
        self.assertEqual(core.missing_aircraft(found, self.community), [])

    def test_agrees_with_the_health_check(self):
        from msfsmodmanager import health
        livery_dir(self.community, "pack-a", "ExampleJet")
        kinds = [p.kind for p in health.check(self.community) if "pack-a" in p.packages and p.kind != "layout"]
        self.assertEqual(kinds, ["no-aircraft"])
        src = os.path.join(self.d, "dl")
        os.makedirs(src)
        livery_dir(src, "pack-a", "ExampleJet")
        self.assertEqual(len(core.missing_aircraft(core.detect(src), self.community)), 1)
        self.aircraft_pkg("ExampleJet")
        self.assertEqual([p.kind for p in health.check(self.community) if "pack-a" in p.packages and p.kind != "layout"], [])
        self.assertEqual(core.missing_aircraft(core.detect(src), self.community), [])

    def test_stock_aircraft_is_not_flagged_and_same_download_counts(self):
        src = os.path.join(self.d, "dl")
        os.makedirs(src)
        livery_dir(src, "pack-s", "Asobo_C152")
        livery_dir(src, "pack-b", "NewJet")
        self.aircraft_pkg("NewJet", name="newjet-aircraft", where=src)
        self.assertEqual(core.missing_aircraft(core.detect(src), self.community), [])

    def test_install_asks_once_with_scripts_and_installs_anyway(self):
        z = os.path.join(self.d, "p.zip")
        src = os.path.join(self.d, "dl")
        os.makedirs(src)
        base = livery_dir(src, "pack-a", "ExampleJet")
        with zipfile.ZipFile(z, "w") as zf:
            for dp, _, fs in os.walk(base):
                for f in fs:
                    full = os.path.join(dp, f)
                    zf.write(full, os.path.join("pack-a", os.path.relpath(full, base)))
            zf.writestr("pack-a/fix.bat", "echo")
        asked = []

        def decide(review):
            asked.append(review)
            return True
        (pkg,) = core.install(z, community=self.community, log=self.log.append, decide=decide)
        self.assertEqual(len(asked), 1)                       # one question for both
        self.assertEqual(len(asked[0].aircraft), 1)
        self.assertEqual(len(asked[0].scripts), 1)
        self.assertFalse(os.path.exists(os.path.join(pkg, "fix.bat")))

    def test_cancel_installs_nothing_and_cli_only_warns(self):
        src = os.path.join(self.d, "dl")
        os.makedirs(src)
        livery_dir(src, "pack-a", "ExampleJet")
        with self.assertRaises(core.InstallCancelled):
            core.install(src, community=self.community, log=self.log.append, decide=lambda r: False)
        self.assertEqual(os.listdir(self.community), [])
        core.install(src, community=self.community, log=self.log.append)    # no decide: warns, installs
        self.assertTrue(any("wasn't found" in m for m in self.log))

    def test_switch_on_turns_the_aircraft_on(self):
        src = os.path.join(self.d, "dl")
        os.makedirs(src)
        livery_dir(src, "pack-a", "ExampleJet")
        off = self.aircraft_pkg("ExampleJet", name="the-jet", where=os.path.join(self.packages, "Community-disabled"))
        core.install(src, community=self.community, log=self.log.append, decide=lambda r: "switch-on")
        self.assertFalse(os.path.exists(off))
        self.assertTrue(os.path.isdir(os.path.join(self.community, "the-jet")))


class ReviewTextTests(unittest.TestCase):
    def test_one_combined_text(self):
        rv = core.Review("x.zip", scripts=["a/fix.bat"], aircraft=[("Pack", "ExampleJet", "missing", "")])
        heading, body, buttons = core.review_text(rv)
        self.assertIn("fix.bat", body)
        self.assertIn("couldn't find", body)
        self.assertNotIn("you don't have", body)
        self.assertEqual([b[0] for b in buttons], ["install"])
        rv.aircraft = [("Pack", "ExampleJet", "off", "/x")]
        self.assertEqual([b[0] for b in core.review_text(rv)[2]], ["switch-on", "install"])
        self.assertEqual([b[0] for b in core.review_text(rv, can_switch_on=False)[2]], ["install"])


if __name__ == "__main__":
    unittest.main()
