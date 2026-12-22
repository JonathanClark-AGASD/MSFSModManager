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


VALID = """Signer's certificate:
\t------------------
\tSigner #0:
\t\tSubject: C=US, O=Example Software Inc, CN=Example Software Ltd
\t\tIssuer : C=US, O=Example CA, CN=Example Code Signing CA

Timestamp is not available

Message digest algorithm  : SHA256
Current message digest    : AA
Calculated message digest : AA

Signature verification: ok

Number of verified signatures: 1
"""
UNTRUSTED = VALID.replace("Signature verification: ok", "Signature verification: failed")
ALTERED = ("(Primary Signature)\n\nMessage digest algorithm  : SHA256\nCurrent message digest    : 47B4 \n"
           "Calculated message digest : 340A     MISMATCH!!!\n\nNumber of verified signatures: 1\nFailed\n")


class SignatureTests(unittest.TestCase):
    def check(self, rc, out, err=""):
        from msfsmodmanager import signature
        return signature.check("/x/Setup.exe", run=lambda argv: (rc, out, err))

    def test_works_offline_with_an_expired_but_timestamped_certificate(self):
        from msfsmodmanager import signature
        seen = []
        signature.check("/x/Setup.exe", run=lambda argv: (seen.extend(argv), (1, "", ""))[1])
        self.assertIn("-ignore-crl", seen)      # else the missing revocation list fails the timestamp
        self.assertIn("-TSA-CAfile", seen)

    def test_valid_names_the_signer(self):
        r = self.check(0, VALID)
        self.assertEqual((r.status, r.signer), ("valid", "Example Software Ltd"))
        self.assertIn("Signed by Example Software Ltd", r.text())

    def test_untrusted_never_claims_verified(self):
        r = self.check(1, UNTRUSTED)
        self.assertEqual(r.status, "untrusted")
        self.assertIn("isn't verified", r.text())
        self.assertNotIn("Signed by", r.text())
        self.assertNotIn("valid", r.text().split(":")[1][:8])

    def test_valid_needs_exit_code_zero(self):
        self.assertNotEqual(self.check(1, VALID).status, "valid")

    def test_altered_unsigned_and_garbage(self):
        self.assertEqual(self.check(1, ALTERED).status, "altered")
        self.assertEqual(self.check(1, "", "Unable to extract existing signature\n").status, "unsigned")
        r = self.check(2, "???")
        self.assertEqual(r.status, "unchecked")
        self.assertIn("couldn't be checked", r.text())

    def test_tool_problems_are_unchecked(self):
        import subprocess
        from msfsmodmanager import signature

        def slow(argv):
            raise subprocess.TimeoutExpired(argv, 1)

        def missing(argv):
            raise FileNotFoundError(2, "No such file")
        self.assertEqual(signature.check("/x", run=slow).status, "unchecked")
        self.assertEqual(signature.check("/x", run=missing).status, "unchecked")


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return json.dumps(self.body).encode()


class VirusTotalTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        from msfsmodmanager import virustotal
        self.vt = virustotal
        self._old = core.CONFIG_HOME
        core.CONFIG_HOME = self._t.name
        self.digest = "a" * 64

    def tearDown(self):
        core.CONFIG_HOME = self._old
        self._t.cleanup()

    def ask(self, **kw):
        seen = []

        def opener(req, timeout):
            seen.append((req, timeout))
            if "error" in kw:
                raise kw["error"]
            return FakeResponse(kw["body"])
        rep = self.vt.lookup(self.digest, key="KEY123", opener=opener)
        return rep, seen

    def http(self, code):
        import urllib.error
        return urllib.error.HTTPError("u", code, "m", {}, None)

    def test_only_the_hash_is_sent_with_a_timeout(self):
        rep, seen = self.ask(body={"data": {"attributes": {"last_analysis_stats": {
            "malicious": 0, "suspicious": 0, "harmless": 60, "undetected": 10}}}})
        (req, timeout), = seen
        self.assertEqual(req.full_url, "https://www.virustotal.com/api/v3/files/" + self.digest)
        self.assertEqual(req.get_method(), "GET")
        self.assertIsNone(req.data)
        self.assertEqual(timeout, self.vt.TIMEOUT)
        self.assertEqual((rep.status, rep.total), ("none", 70))
        self.assertNotIn("safe", rep.text().replace("not a guarantee it is safe", ""))

    def test_flagged(self):
        rep, _ = self.ask(body={"data": {"attributes": {"last_analysis_stats": {
            "malicious": 3, "suspicious": 1, "harmless": 50, "undetected": 10}}}})
        self.assertEqual((rep.status, rep.flagged), ("flagged", 4))

    def test_unknown_is_not_clean(self):
        rep, _ = self.ask(error=self.http(404))
        self.assertEqual(rep.status, "unknown")
        self.assertIn("doesn't mean it is clean", rep.text())

    def test_bad_key_rate_limit_offline_garbage(self):
        import urllib.error
        self.assertEqual(self.ask(error=self.http(401))[0].status, "badkey")
        self.assertEqual(self.ask(error=self.http(429))[0].status, "limit")
        self.assertEqual(self.ask(error=self.http(500))[0].status, "error")
        self.assertEqual(self.ask(error=urllib.error.URLError("no route"))[0].status, "offline")
        self.assertEqual(self.ask(error=TimeoutError())[0].status, "offline")
        self.assertEqual(self.ask(body={"data": {}})[0].status, "error")

    def test_key_file_is_private_and_not_in_backups_or_text(self):
        from msfsmodmanager import backup
        self.vt.save_key("  abc123DEF  ")
        self.assertEqual(self.vt.load_key(), "abc123DEF")
        self.assertEqual(os.stat(self.vt.key_path()).st_mode & 0o777, 0o600)
        self.assertFalse(os.path.exists(os.path.join(self.vt.key_path() + ".tmp")))
        self.assertIsNone(backup._kind("virustotal.key"))
        self.assertNotIn("abc123DEF", json.dumps(core.load_settings()))
        for st in ("none", "flagged", "unknown", "badkey", "limit", "offline", "error"):
            self.assertNotIn("abc123DEF", self.vt.Report(st, 1, 2).text())
        self.vt.save_key("")
        self.assertEqual(self.vt.load_key(), "")
        with self.assertRaises(ValueError):
            self.vt.save_key("has space or / slash")

    def test_without_a_key_nothing_is_offered(self):
        self.assertFalse(self.vt.available())
        self.assertEqual(self.vt.lookup(self.digest, opener=lambda *a: self.fail("no request")).status, "badkey")

    def test_network_permission_is_read_from_the_flatpak_info(self):
        import builtins
        import io
        real = builtins.open

        def fake(shares):
            def op(path, *a, **k):
                if path == "/.flatpak-info":
                    return io.StringIO(f"[Context]\nshares={shares}\n")
                return real(path, *a, **k)
            return op
        builtins.open = fake("ipc;")
        try:
            self.assertFalse(self.vt.network_allowed())
            builtins.open = fake("network;ipc;")
            self.assertTrue(self.vt.network_allowed())
        finally:
            builtins.open = real

    def test_sha256_of_a_file(self):
        f = os.path.join(self._t.name, "f.bin")
        with open(f, "wb") as fh:
            fh.write(b"abc")
        self.assertEqual(self.vt.sha256(f), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


def _gtk4():
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except (ImportError, ValueError):
        return False


@unittest.skipUnless(_gtk4(), "needs GTK 4")
class DropRoutingTests(unittest.TestCase):
    def test_installers_go_to_the_confirmation_not_the_add_on_install(self):
        from types import SimpleNamespace
        from unittest import mock
        from msfsmodmanager import app
        calls, toasts = [], []
        win = SimpleNamespace(_confirm_installer=calls.append, toast=toasts.append)
        with mock.patch.object(app.core, "sim_running", return_value=False), \
                mock.patch.object(app, "InstallDialog") as dlg:
            app.Window.install(win, ["/d/Setup.EXE", "/d/pack.zip"])
            self.assertEqual(calls, ["/d/Setup.EXE"])
            dlg.assert_called_once_with(win, ["/d/pack.zip"])
        with mock.patch.object(app.core, "sim_running", return_value=True), \
                mock.patch.object(app, "InstallDialog") as dlg:
            calls.clear()
            app.Window.install(win, ["/d/a.msi"])
            self.assertEqual(calls, [])                      # sim running: refused with a toast
            self.assertTrue(toasts and "Close MSFS" in toasts[-1])
            dlg.assert_not_called()


class NeverOfferedToRunTests(unittest.TestCase):
    def test_a_program_inside_an_add_on_is_left_out_and_never_offered(self):
        with tempfile.TemporaryDirectory() as d:
            community = os.path.join(d, "Community")
            os.makedirs(community)
            z = os.path.join(d, "p.zip")
            toolbar_zip(z, extra=["Setup.exe"])
            asked = []
            (pkg,) = core.install(z, community=community, log=lambda m: None,
                                  decide=lambda r: asked.append(r) or True)
            self.assertFalse(os.path.exists(os.path.join(pkg, "Setup.exe")))
            self.assertEqual(asked[0].programs, ["pushback/Setup.exe"])
            self.assertFalse(hasattr(asked[0], "run"))


if __name__ == "__main__":
    unittest.main()
