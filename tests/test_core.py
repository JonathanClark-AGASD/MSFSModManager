"""Unit tests that need no sim install: python3 -m unittest discover -s tests"""
import json
import os
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from msfsmodmanager import core, ktx  # noqa: E402


def make_dds_bc1(path, w=8, h=8, mips=2):
    """Tiny legacy-header DXT1 DDS with recognisable block bytes."""
    hdr = bytearray(128)
    hdr[:4] = b"DDS "
    struct.pack_into("<I", hdr, 4, 124)
    struct.pack_into("<II", hdr, 12, h, w)
    struct.pack_into("<I", hdr, 28, mips)
    hdr[84:88] = b"DXT1"
    data = bytearray()
    for i in range(mips):
        blocks = max(1, (w >> i) // 4) * max(1, (h >> i) // 4)
        data += bytes([i + 1]) * (8 * blocks)
    with open(path, "wb") as fh:
        fh.write(hdr + data)
    return bytes(data)


def make_ref_ktx2(path, vk=133):
    dfd = b"\x2c\x00\x00\x00" + bytes(40)
    kv = b"ASOBO_flags\x00MIPMAP\x00"
    kvd = struct.pack("<I", len(kv)) + kv
    kvd += b"\0" * ((-len(kvd)) % 4)
    out = bytearray(ktx.KTX_ID)
    out += struct.pack("<9I", vk, 1, 4, 4, 0, 0, 1, 1, 0)
    dfd_off = 80 + 24
    out += struct.pack("<4I2Q", dfd_off, len(dfd), dfd_off + len(dfd), len(kvd), 0, 0)
    data_off = dfd_off + len(dfd) + len(kvd)
    out += struct.pack("<3Q", data_off, 8, 8)
    out += dfd + kvd + bytes(8)
    with open(path, "wb") as fh:
        fh.write(out)
    return dfd, kvd


class KtxTests(unittest.TestCase):
    def test_rewrap_keeps_payload_and_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            src, ref, dst = (os.path.join(d, n) for n in ("a.dds", "ref.ktx2", "out.ktx2"))
            payload = make_dds_bc1(src)
            dfd, kvd = make_ref_ktx2(ref)
            vk, w, h, mips = ktx.dds_to_ktx2(src, ref, dst, {})
            self.assertEqual((vk, w, h, mips), (133, 8, 8, 2))
            with open(dst, "rb") as fh:
                k = fh.read()
            self.assertEqual(k[:12], ktx.KTX_ID)
            dfdo, dfdl, kvdo, kvdl = struct.unpack_from("<4I", k, 48)
            self.assertEqual(k[dfdo:dfdo + dfdl], dfd)
            self.assertEqual(k[kvdo:kvdo + kvdl], kvd)
            o0, l0, _ = struct.unpack_from("<3Q", k, 80)
            o1, l1, _ = struct.unpack_from("<3Q", k, 104)
            self.assertEqual(k[o0:o0 + l0] + k[o1:o1 + l1], payload)  # level 0 then 1
            self.assertLess(o1, o0)  # smallest level stored first
            self.assertEqual(o0 % 8, 0)


class CoreTests(unittest.TestCase):
    def test_cfg_value_strips_quotes_comments_and_invisible_chars(self):
        raw = 'atc_id = "N928NK‎‎" ; reg\ntexture = "LH_AINH" ; folder\n'
        self.assertEqual(core.cfg_value(raw, "atc_id"), "N928NK")
        self.assertEqual(core.cfg_value(raw, "texture"), "LH_AINH")

    def test_vdf_paths(self):
        vdf = '"libraryfolders"\n{\n "0"\n {\n  "path"  "/games/lib"\n  "apps"\n  {\n   "2537590"  "1"\n  }\n }\n}'
        self.assertEqual(core._vdf_paths(vdf), [{"path": "/games/lib", "apps": {"2537590"}}])

    def test_install_native_package_fixes_layout_and_refuses_programs(self):
        with tempfile.TemporaryDirectory() as d:
            community = os.path.join(d, "Community")
            os.makedirs(community)
            z = os.path.join(d, "pkg.zip")
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("my-mod/manifest.json", json.dumps({"title": "My Mod", "content_type": "MISC"}))
                zf.writestr("my-mod/layout.json", json.dumps({"content": [{"path": "a.txt", "size": 999}]}))
                zf.writestr("my-mod/a.txt", "hello")
                zf.writestr("my-mod/html_ui/panel.js", "// runs inside the sim")
                zf.writestr("my-mod/MSFSLayoutGenerator.exe", "MZ")
            out = core.install(z, community=community, log=lambda m: None)
            pkg = out[0]
            self.assertEqual(os.path.basename(pkg), "my-mod")
            self.assertEqual(core.layout_problems(pkg), [])
            self.assertFalse(os.path.exists(os.path.join(pkg, "MSFSLayoutGenerator.exe")))
            self.assertTrue(os.path.exists(os.path.join(pkg, "html_ui", "panel.js")))

            bad = os.path.join(d, "bad.zip")
            with zipfile.ZipFile(bad, "w") as zf:
                zf.writestr("x/manifest.json", "{}")
                zf.writestr("x/setup.exe", "MZ")
            with self.assertRaises(core.InstallError):
                core.install(bad, community=community, log=lambda m: None)

    def test_zip_path_traversal_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            z = os.path.join(d, "evil.zip")
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("../escape.txt", "nope")
            with self.assertRaises(core.InstallError):
                core.extract(z, os.path.join(d, "out"))
            self.assertFalse(os.path.exists(os.path.join(d, "escape.txt")))

    def test_disable_and_enable_package(self):
        with tempfile.TemporaryDirectory() as d:
            community = os.path.join(d, "Packages", "Community")
            pkg = os.path.join(community, "mod")
            os.makedirs(pkg)
            with open(os.path.join(pkg, "manifest.json"), "w") as fh:
                json.dump({"title": "Mod"}, fh)
            p = core.scan_packages(community)[0]
            core.set_enabled(p, False, community)
            p = core.scan_packages(community)[0]
            self.assertFalse(p.enabled)
            self.assertTrue(os.path.isdir(os.path.join(d, "Packages", "Community-disabled", "mod")))
            core.set_enabled(p, True, community)
            self.assertTrue(core.scan_packages(community)[0].enabled)


def make_pkg(parent, name, version="1.0.0", extra_files=None):
    pkg = os.path.join(parent, name)
    os.makedirs(pkg, exist_ok=True)
    with open(os.path.join(pkg, "manifest.json"), "w") as fh:
        json.dump({"title": name, "package_version": version, "content_type": "MISC"}, fh)
    for rel, text in (extra_files or {"a.txt": "hello"}).items():
        full = os.path.join(pkg, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text)
    core.write_layout(pkg)
    return pkg


def zip_pkg(path, name, version):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{name}/manifest.json", json.dumps({"title": name, "package_version": version}))
        zf.writestr(f"{name}/a.txt", "v" + version)
        zf.writestr(f"{name}/layout.json", json.dumps({"content": []}))


class NewFeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self._settings = (core.CONFIG_HOME, core.SETTINGS_FILE, core.DATA_HOME)
        core.CONFIG_HOME = os.path.join(self.d, "config")
        core.SETTINGS_FILE = os.path.join(core.CONFIG_HOME, "settings.json")
        core.DATA_HOME = os.path.join(self.d, "data")

    def tearDown(self):
        core.CONFIG_HOME, core.SETTINGS_FILE, core.DATA_HOME = self._settings
        self.tmp.cleanup()

    def test_steam_log_running_state(self):
        start = "[t] AppID 2537590 adding PID 5 as a tracked process\n"
        stop = "[t] Remove 2537590 from running list\n"
        self.assertTrue(core._sim_in_steam_log(start))
        self.assertFalse(core._sim_in_steam_log(start + stop))
        self.assertTrue(core._sim_in_steam_log(start + stop + start))
        self.assertFalse(core._sim_in_steam_log("[t] AppID 123 adding PID 5 as a tracked process"))

    def test_compare_versions(self):
        self.assertEqual(core.compare_versions("1.2.0", "1.10.0"), "newer")
        self.assertEqual(core.compare_versions("2.0", "1.9"), "older")
        self.assertEqual(core.compare_versions("1.0", "1.0"), "same")
        self.assertEqual(core.compare_versions("", "1.0"), "")

    def test_update_is_detected_then_applied(self):
        old, new = os.path.join(self.d, "old.zip"), os.path.join(self.d, "new.zip")
        zip_pkg(old, "mod", "1.0.0")
        zip_pkg(new, "mod", "1.1.0")
        core.install(old, community=self.community, log=lambda m: None)
        with self.assertRaises(core.AlreadyInstalled) as cm:
            core.install(new, community=self.community, log=lambda m: None)
        self.assertEqual((cm.exception.old, cm.exception.new, cm.exception.change), ("1.0.0", "1.1.0", "newer"))
        orig_trash = core.trash
        core.trash = lambda p: __import__("shutil").rmtree(p)   # no desktop trash in tests
        try:
            core.install(new, community=self.community, replace=True, log=lambda m: None)
        finally:
            core.trash = orig_trash
        self.assertEqual(core.package_version(os.path.join(self.community, "mod")), "1.1.0")

    def test_extracted_download_is_moved_not_copied(self):
        z = os.path.join(self.d, "m.zip")
        zip_pkg(z, "mod", "1.0")
        seen = []
        core.install(z, community=self.community, log=lambda m: None, progress=seen.append)
        self.assertTrue(os.path.isfile(os.path.join(self.community, "mod", "a.txt")))
        self.assertIn(None, seen)   # 'working' pulse while extracting
        self.assertFalse(os.listdir(os.path.join(self.d, "Packages", ".mlm-work")))  # work folder cleaned

    def test_copy_reports_progress_and_checks_space(self):
        src = make_pkg(self.d, "src", extra_files={"big.bin": "x" * 5000, "b.txt": "y"})
        seen = []
        core._copy_tree(src, os.path.join(self.community, "copy"), progress=seen.append)
        self.assertAlmostEqual(seen[-1], 1.0, places=2)
        with self.assertRaises(core.InstallError):
            core.check_space(self.d, 10 ** 15)

    def test_remove_undo_and_permanent_delete(self):
        pkg = make_pkg(self.community, "mod")
        p = core.scan_packages(self.community)[0]
        r = core.remove_package(p, self.community)
        self.assertFalse(os.path.exists(pkg))
        self.assertEqual(core.scan_packages(self.community), [])
        r.undo()
        self.assertTrue(os.path.isfile(os.path.join(pkg, "a.txt")))
        r2 = core.remove_package(core.scan_packages(self.community)[0], self.community)
        r2.finish(permanent=True)
        self.assertFalse(os.path.exists(pkg))
        self.assertEqual(os.listdir(core.held_dir(self.community)), [])
        with self.assertRaises(core.InstallError):
            r2.undo()

    def test_profiles(self):
        make_pkg(self.community, "a")
        make_pkg(self.community, "b")
        pk = {p.name: p for p in core.scan_packages(self.community)}
        core.set_enabled(pk["b"], False, self.community)
        core.save_profile("only a", core.scan_packages(self.community))
        pk = {p.name: p for p in core.scan_packages(self.community)}
        core.set_enabled(pk["b"], True, self.community)
        core.set_enabled(pk["a"], False, self.community)
        make_pkg(self.community, "c")  # installed after the profile: left alone
        changed, missing = core.apply_profile("only a", self.community)
        state = {p.name: p.enabled for p in core.scan_packages(self.community)}
        self.assertEqual((changed, missing), (2, []))
        self.assertEqual(state, {"a": True, "b": False, "c": True})
        core.delete_profile("only a")
        self.assertEqual(core.profiles(), {})

    def test_ini_edit_keeps_crlf_comments_and_layout(self):
        pkg = make_pkg(self.community, "lsh-maddogx-aircraft",
                       extra_files={"Data/maddogx.ini": "[SYSTEM]\r\n; comment\r\nPNFCalls=1\r\n"
                                                        "[SOUND]\r\nVolCockpit=60\r\nVolAC=40\r\n"})
        core.save_maddog_settings({("SOUND", "VolCockpit"): "85", ("SYSTEM", "PNFCalls"): "0"}, self.community)
        raw = open(os.path.join(pkg, "Data", "maddogx.ini"), "rb").read()
        self.assertEqual(raw, b"[SYSTEM]\r\n; comment\r\nPNFCalls=0\r\n[SOUND]\r\nVolCockpit=85\r\nVolAC=40\r\n")
        self.assertEqual(core.layout_problems(pkg), [])
        backup = os.path.join(core.DATA_HOME, "backups", "maddogx.ini.original")
        self.assertIn(b"VolCockpit=60", open(backup, "rb").read())
        vals = core.read_ini_values(os.path.join(pkg, "Data", "maddogx.ini"))
        self.assertEqual(vals[("SOUND", "VolCockpit")], "85")
        with self.assertRaises(core.InstallError):
            core.save_maddog_settings({("SOUND", "Nope"): "1"}, self.community)


if __name__ == "__main__":
    unittest.main()
