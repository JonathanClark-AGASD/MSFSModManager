"""Safer installs: leaving scripts out, the missing-aircraft check, installer checks."""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from msfsmodmanager import core  # noqa: E402

HAS_GI = bool(__import__("importlib").util.find_spec("gi"))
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


if __name__ == "__main__":
    unittest.main()
