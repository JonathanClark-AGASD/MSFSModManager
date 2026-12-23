"""Unit tests that need no sim install: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401

from msfsmodmanager import core, ktx  # noqa: E402


def rb(path):
    with open(path, "rb") as fh:
        return fh.read()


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

    def test_layout_case_differences_are_not_problems(self):
        with tempfile.TemporaryDirectory() as d:
            community = os.path.join(d, "Packages", "Community")
            os.makedirs(community)
            layout = json.dumps({"content": [
                {"path": "contentinfo/case-mod/thumbnail.jpg", "size": 3, "date": 1},
                {"path": "SimObjects\\Airplanes\\A\\MODEL\\a.bin", "size": 4, "date": 1}]})
            z = os.path.join(d, "pkg.zip")
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr("case-mod/manifest.json", json.dumps({"title": "Case", "content_type": "MISC"}))
                zf.writestr("case-mod/layout.json", layout)
                zf.writestr("case-mod/ContentInfo/case-mod/Thumbnail.JPG", "jpg")
                zf.writestr("case-mod/SimObjects/Airplanes/A/model/a.bin", "data")
            pkg = core.install(z, community=community, log=lambda m: None)[0]
            self.assertEqual(core.layout_problems(pkg), [])
            with open(os.path.join(pkg, "layout.json")) as fh:
                self.assertEqual(fh.read(), layout)          # the author's file, not rebuilt
            # real differences are still reported
            with open(os.path.join(pkg, "SimObjects/Airplanes/A/model/a.bin"), "w") as fh:
                fh.write("longer")
            os.remove(os.path.join(pkg, "ContentInfo/case-mod/Thumbnail.JPG"))
            with open(os.path.join(pkg, "extra.bin"), "w") as fh:
                fh.write("x")
            self.assertEqual(core.layout_problems(pkg), [
                "missing: contentinfo/case-mod/thumbnail.jpg",
                "size differs: SimObjects/Airplanes/A/MODEL/a.bin", "not listed: extra.bin"])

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
        raw = rb(os.path.join(pkg, "Data", "maddogx.ini"))
        self.assertEqual(raw, b"[SYSTEM]\r\n; comment\r\nPNFCalls=0\r\n[SOUND]\r\nVolCockpit=85\r\nVolAC=40\r\n")
        self.assertEqual(core.layout_problems(pkg), [])
        backup = os.path.join(core.DATA_HOME, "backups", "maddogx.ini.original")
        self.assertIn(b"VolCockpit=60", rb(backup))
        vals = core.read_ini_values(os.path.join(pkg, "Data", "maddogx.ini"))
        self.assertEqual(vals[("SOUND", "VolCockpit")], "85")
        with self.assertRaises(core.InstallError):
            core.save_maddog_settings({("SOUND", "Nope"): "1"}, self.community)


class V3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self._saved = (core.DATA_HOME, core._community_cache)
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community

    def tearDown(self):
        core.DATA_HOME, core._community_cache = self._saved
        self.tmp.cleanup()

    def test_default_aircraft_from_streamed_packages(self):
        from msfsmodmanager import aircraft
        streamed = os.path.join(self.d, "Packages", "StreamedPackages")
        for n in ("fs24-asobo-aircraft-c152", "fs20-asobo-aircraft-c152", "fs24-asobo-aircraft-c152-livery-x",
                  "fs24-microsoft-aircraft-dc3", "fs20-asobo-aircraft-l39-reno-common",
                  "fs24-someone-aircraft-new-thing", "fs24-asobo-scenery-x"):
            os.makedirs(os.path.join(streamed, n))
        local = os.path.join(self.d, "Packages", "Official2024", "Steam", "microsoft-aircraft-dc3-temp")
        os.makedirs(local)
        with open(os.path.join(local, "layout.json"), "w") as fh:
            fh.write("x" * 100)
        os.makedirs(os.path.join(self.d, "Packages", "Official2024", "Steam", "asobo-aircraft-b737max"))
        got = {a.name: a for a in aircraft.default_aircraft(self.community)}
        self.assertEqual(sorted(got), ["Boeing 737 MAX 8", "Cessna 152", "Douglas DC-3", "New Thing"])
        self.assertEqual(got["Douglas DC-3"].maker, "Microsoft")
        self.assertEqual((got["Douglas DC-3"].installed, got["Douglas DC-3"].size), (True, 100))
        self.assertFalse(got["Cessna 152"].installed)
        order = [a.name for a in aircraft.default_aircraft(self.community)]
        self.assertEqual(order[:2], ["Boeing 737 MAX 8", "Douglas DC-3"])   # installed ones first

    def test_installed_aircraft_counts_liveries(self):
        from msfsmodmanager import aircraft
        pkg = make_pkg(self.community, "my-plane", extra_files={
            "SimObjects/Airplanes/MyPlane/aircraft.cfg": "[GENERAL]\n",
            "SimObjects/Airplanes/MyPlane/liveries/me/N1/livery.cfg": '[GENERAL]\nname="N1"\n[FLTSIM.0]\natc_id="N1"\n'})
        got = aircraft.installed_aircraft(community=self.community)
        self.assertEqual([(a.package.name, a.folders) for a in got], [("my-plane", ["MyPlane"])])

    def test_installer_staging_and_commands(self):
        from msfsmodmanager import installers
        prefix = os.path.join(self.d, "compatdata", "2537590", "pfx")
        os.makedirs(os.path.join(prefix, "drive_c"))
        z = os.path.join(self.d, "Navigraph Setup.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("setup/Install.exe", "MZ")
            zf.writestr("setup/extra/helper.msi", "x")
        found = installers.stage(z, prefix)
        self.assertEqual([os.path.basename(f) for f in found], ["Install.exe", "helper.msi"])
        self.assertTrue(found[0].startswith(os.path.join(prefix, installers.STAGING_REL)))
        cmd = installers.command(found[1], prefix, ("proton", "/p/proton"))
        self.assertIn("msiexec", cmd)
        self.assertIn(f"STEAM_COMPAT_DATA_PATH={os.path.dirname(prefix)}", cmd)
        self.assertEqual(core.windows_path(found[0], prefix),
                         "C:\\" + os.path.relpath(found[0], os.path.join(prefix, "drive_c")).replace("/", "\\"))
        installers.cleanup(prefix)
        self.assertFalse(os.path.exists(os.path.join(prefix, installers.STAGING_REL)))
        with self.assertRaises(core.InstallError):
            installers.stage(os.path.join(self.d, "notes.txt"), prefix)

    def test_storage_report(self):
        from msfsmodmanager import storage
        pk = os.path.join(self.d, "Packages")
        make_pkg(self.community, "my-plane", extra_files={"SimObjects/Airplanes/MyPlane/aircraft.cfg": "x" * 50})
        stock = os.path.join(pk, "Official2024", "Steam", "asobo-aircraft-c152-temp")
        other = os.path.join(pk, "Official2024", "Steam", "asobo-airport-kseb")
        for d, n in ((stock, 300), (other, 200), (os.path.join(pk, "StreamedPackages", "fs24-x"), 7)):
            os.makedirs(d)
            with open(os.path.join(d, "f"), "w") as fh:
                fh.write("x" * n)
        r = storage.scan(community=self.community)
        kinds = {i.category: i for i in r.items}
        self.assertEqual(kinds["stock"].name, "Cessna 152")
        self.assertEqual((kinds["stock"].size, kinds["official"].size, kinds["streamed"].size), (300, 200, 7))
        self.assertIn("aircraft", kinds)
        self.assertEqual(r.total, sum(n for _, _, n in r.by_category()))
        self.assertEqual([k for k, _, _ in r.by_category()],
                         [k for k, _ in storage.CATEGORIES if k in kinds])   # fixed order, not by size
        self.assertGreater(r.drive, 0)

    def test_store_addons_from_content_list(self):
        from msfsmodmanager import store
        pk = os.path.join(self.d, "Packages")
        prof = os.path.join(self.d, "SomeProfile")
        os.makedirs(prof)
        with open(os.path.join(prof, "Content.xml"), "w") as fh:
            fh.write('<Packages>\n<Package name="fs24-asobo-aircraft-c152" active="Activated"/>\n'
                     '<Package name="fs20-acme-kxyz-airport" active="UserDisabled"/>\n'
                     '<Package name="fs24-acme-kxyz-airport" active="Activated"/>\n'
                     '<Package name="fs20-4simmers-b787-10-liveries-pack" active="UserDisabled"/>\n'
                     '<Package name="communityfs24-my-livery" active="Activated"/>\n</Packages>')
        off = os.path.join(pk, "Official2024", "Steam", "acme-kxyz-airport")
        os.makedirs(off)
        with open(os.path.join(off, "manifest.json"), "w") as fh:
            json.dump({"title": "KXYZ Example Field", "manufacturer": "Acme", "content_type": "SCENERY",
                       "export_type": "Marketplace"}, fh)
        items = {i.id: i for i in store.store_addons(self.community)}
        self.assertEqual(sorted(items), ["4simmers-b787-10-liveries-pack", "acme-kxyz-airport"])
        kxyz = items["acme-kxyz-airport"]
        self.assertEqual((kxyz.name, kxyz.publisher, kxyz.installed, kxyz.enabled),
                         ("KXYZ Example Field", "Acme", True, True))
        self.assertEqual(kxyz.made_for, "MSFS 2020 and MSFS 2024")
        b787 = items["4simmers-b787-10-liveries-pack"]
        self.assertEqual((b787.name, b787.publisher, b787.enabled), ("B787 10 Liveries Pack", "4Simmers", False))

    def test_compat_tool_lookup(self):
        from msfsmodmanager import installers
        steam = os.path.join(self.d, "steam")
        os.makedirs(os.path.join(steam, "config"))
        with open(os.path.join(steam, "config", "config.vdf"), "w") as fh:
            fh.write('"CompatToolMapping"\n{\n "0"\n {\n  "name" "proton_experimental"\n }\n'
                     ' "2537590"\n {\n  "name" "GE-Proton10-32"\n }\n}')
        self.assertEqual(installers.compat_tool_name(steam), "GE-Proton10-32")


class ConvertTests(unittest.TestCase):
    """The general 2020 → 2024 converter, on a made-up 2024-format aircraft."""

    def setUp(self):
        from msfsmodmanager import convert
        self.convert = convert
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self._saved = (core.DATA_HOME, core._community_cache, core.trash)
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community
        self.trashed = []
        core.trash = lambda p: (self.trashed.append(p), shutil.rmtree(p))
        # a 2024-format aircraft: its own livery keeps FUSELAGE outside; the model uses WINGS too
        ac = os.path.join(self.community, "acme-jet", "SimObjects", "Airplanes", "ACME_JET_NATIVE")
        own = os.path.join(ac, "liveries", "acme", "House", "texture.exterior")
        os.makedirs(own)
        self.ref_dfd, _ = make_ref_ktx2(os.path.join(own, "FUSELAGE.PNG.KTX2"))
        with open(os.path.join(own, "FUSELAGE.PNG.KTX2.json"), "w") as fh:
            fh.write('{"Version":2}')
        with open(os.path.join(ac, "liveries", "acme", "House", "livery.cfg"), "w") as fh:
            fh.write('[GENERAL]\nname="House"\n')
        os.makedirs(os.path.join(ac, "common", "texture"))
        make_ref_ktx2(os.path.join(ac, "common", "texture", "WINGS.PNG.KTX2"))
        os.makedirs(os.path.join(ac, "common", "model"))
        with open(os.path.join(ac, "common", "model", "jet_ext.gltf"), "w") as fh:
            json.dump({"images": [{"uri": "../../liveries/acme/House/texture.exterior/FUSELAGE.PNG.KTX2"},
                                  {"uri": "../texture/WINGS.PNG.KTX2"}]}, fh)
        with open(os.path.join(ac, "common", "model", "jet_interior.gltf"), "w") as fh:
            json.dump({"images": [{"uri": "../texture/PANEL.PNG.KTX2"}]}, fh)
        with open(os.path.join(ac, "aircraft.cfg"), "w") as fh:
            fh.write("[GENERAL]\n")

    def tearDown(self):
        core.DATA_HOME, core._community_cache, core.trash = self._saved
        self.tmp.cleanup()

    def make_2020(self, textures=("FUSELAGE", "WINGS", "OLDPART"), base="ACME_JET"):
        pkg = os.path.join(self.community, "old-acme-livery")
        ac = os.path.join(pkg, "SimObjects", "Airplanes", "ACME_JET_PAINT")
        tex = os.path.join(ac, "texture.paint")
        os.makedirs(tex)
        self.blocks = {t: make_dds_bc1(os.path.join(tex, t + ".PNG.DDS")) for t in textures}
        with open(os.path.join(ac, "aircraft.cfg"), "w") as fh:
            fh.write(f'[VARIATION]\nbase_container="..\\{base}"\n[FLTSIM.0]\ntexture="paint"\n'
                     'atc_id="N123AB"\nui_variation="Acme Air"\nui_createdby="Pat"\n')
        with open(os.path.join(pkg, "manifest.json"), "w") as fh:
            json.dump({"title": "Acme Air", "content_type": "LIVERY"}, fh)
        core.write_layout(pkg)
        return pkg, os.path.join(ac, "aircraft.cfg")

    def test_target_learnt_from_the_aircraft(self):
        (t,) = self.convert.targets(self.community)
        self.assertEqual(t.folder, "ACME_JET_NATIVE")
        self.assertEqual(t.placement["FUSELAGE.PNG.KTX2"], ["texture.exterior"])
        self.assertEqual(t.placement["WINGS.PNG.KTX2"], ["texture.exterior"])
        self.assertEqual(t.placement["PANEL.PNG.KTX2"], ["texture.interior"])
        self.assertFalse(t.locked)

    def test_check_matches_by_name_and_textures(self):
        _, cfg = self.make_2020()
        c = self.convert.check(cfg, self.convert.targets(self.community))
        self.assertTrue(c.ok)
        self.assertEqual((c.used, c.total), (2, 3))

    def test_check_refuses_a_remodelled_aircraft(self):
        _, cfg = self.make_2020(("NOSE", "TAIL", "FIN", "WINGS"))
        c = self.convert.check(cfg, self.convert.targets(self.community))
        self.assertFalse(c.ok)
        self.assertIn("Too few match", " ".join(c.notes))

    def test_convert_keeps_original_and_reverts(self):
        pkg, _ = self.make_2020()
        lv = next(lv for lv in core.scan(self.community) if lv.package == "old-acme-livery")
        self.assertTrue(lv.legacy)
        new = self.convert.convert_installed(lv, self.community, log=lambda *_: None)
        self.assertEqual(os.path.basename(new), "pat-acme-jet-livery-n123ab")
        self.assertFalse(os.path.exists(pkg))           # moved out of Community, not deleted
        liv = os.path.join(new, "SimObjects", "Airplanes", "ACME_JET_NATIVE", "liveries", "pat", "N123AB")
        out = rb(os.path.join(liv, "texture.exterior", "FUSELAGE.PNG.KTX2"))
        self.assertIn(self.blocks["FUSELAGE"][32:] + self.blocks["FUSELAGE"][:32], out)   # KTX2: smallest mip first
        self.assertIn(self.ref_dfd, out)
        self.assertTrue(os.path.exists(os.path.join(liv, "texture.exterior", "WINGS.PNG.KTX2")))
        self.assertFalse(os.path.exists(os.path.join(liv, "texture.exterior", "OLDPART.PNG.KTX2")))
        cfg = core.read_text(os.path.join(liv, "livery.cfg"))
        self.assertIn('name="Acme Air"', cfg)
        self.assertNotIn("required_tags", cfg)
        self.assertIn("pat-acme-jet-livery-n123ab", self.convert.records())
        conv = next(lv for lv in core.scan(self.community) if lv.package == "pat-acme-jet-livery-n123ab")
        self.assertFalse(conv.legacy)
        back = self.convert.revert("pat-acme-jet-livery-n123ab", self.community)
        self.assertEqual(back, pkg)
        self.assertTrue(os.path.exists(os.path.join(pkg, "manifest.json")))
        self.assertEqual(self.trashed, [new])
        self.assertEqual(self.convert.records(), {})
        with self.assertRaises(core.InstallError):
            self.convert.revert("pat-acme-jet-livery-n123ab", self.community)


    def test_convert_in_community2024_stays_there(self):
        pkg, _ = self.make_2020()
        c24 = os.path.join(self.d, "Packages", "Community2024")
        os.makedirs(c24)
        shutil.move(pkg, c24)
        lv = next(lv for lv in core.scan(self.community) if lv.package == "old-acme-livery")
        self.assertTrue(lv.only2024)
        new = self.convert.convert_installed(lv, self.community, log=lambda *_: None)
        self.assertEqual(os.path.dirname(new), c24)
        self.assertEqual(self.convert.records()["pat-acme-jet-livery-n123ab"]["folder"], "Community2024")
        back = self.convert.revert("pat-acme-jet-livery-n123ab", self.community)
        self.assertEqual(back, os.path.join(c24, "old-acme-livery"))
        self.assertEqual(self.trashed, [new])

    def test_target_aircraft_in_community2024(self):
        c24 = os.path.join(self.d, "Packages", "Community2024")
        os.makedirs(c24)
        shutil.move(os.path.join(self.community, "acme-jet"), c24)
        (t,) = self.convert.targets(self.community)
        self.assertEqual(t.folder, "ACME_JET_NATIVE")


class NameTests(unittest.TestCase):
    def setUp(self):
        from msfsmodmanager import names
        self.names = names
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self._saved = (core.DATA_HOME, core._community_cache)
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community

    def tearDown(self):
        core.DATA_HOME, core._community_cache = self._saved
        self.tmp.cleanup()

    def test_set_cfg_value_keeps_the_rest(self):
        text = '[VERSION]\r\nmajor = 1\r\n\r\n[GENERAL]\r\nName = "Old"  ; note\r\nother=1\r\n'
        out = self.names.set_cfg_value(text, "general", "name", "New One")
        self.assertEqual(out, text.replace('"Old"', '"New One"'))
        out = self.names.set_cfg_value("[FLTSIM.0]\ntitle=x\n[OTHER]\nui_variation=y\n", "FLTSIM.0",
                                       "ui_variation", "Z")
        self.assertEqual(out, '[FLTSIM.0]\nui_variation = "Z"\ntitle=x\n[OTHER]\nui_variation=y\n')

    def test_scan_all_includes_switched_off_liveries(self):
        make_pkg(self.community, "on-livery", extra_files={
            "SimObjects/Airplanes/JET/liveries/me/On/livery.cfg": '[GENERAL]\nname="On"\n'})
        make_pkg(core.disabled_path(self.community), "off-livery", extra_files={
            "SimObjects/Airplanes/JET/liveries/me/Off/livery.cfg": '[GENERAL]\nname="Off"\n'})
        self.assertEqual([lv.name for lv in core.scan(self.community)], ["On"])
        self.assertEqual({lv.name: lv.enabled for lv in core.scan_all(self.community)}, {"On": True, "Off": False})

    def test_rename_package_and_restore(self):
        make_pkg(self.community, "acme-scenery")
        p = next(p for p in core.scan_packages(self.community) if p.name == "acme-scenery")
        subj = self.names.for_package(p)
        self.assertIsNone(subj.original)
        self.names.rename(subj, '  My "Field"  ')
        p = next(p for p in core.scan_packages(self.community) if p.name == "acme-scenery")
        self.assertEqual(p.title, "My Field")
        subj = self.names.for_package(p)
        self.assertEqual(subj.original, "acme-scenery")
        self.names.rename(subj, "Second")            # renaming again keeps the first original
        p = next(p for p in core.scan_packages(self.community) if p.name == "acme-scenery")
        self.assertEqual(self.names.restore(self.names.for_package(p)), "acme-scenery")
        p = next(p for p in core.scan_packages(self.community) if p.name == "acme-scenery")
        self.assertEqual(p.title, "acme-scenery")
        self.assertIsNone(self.names.for_package(p).original)

    def test_rename_liveries_native_and_2020(self):
        rel_n = "SimObjects/Airplanes/JET/liveries/me/One/livery.cfg"
        rel_o = "SimObjects/Airplanes/JET_OLD/aircraft.cfg"
        make_pkg(self.community, "my-liveries", extra_files={
            rel_n: '[GENERAL]\nname="One"\n',
            rel_o: '[VARIATION]\nbase_container="..\\JET"\n[FLTSIM.0]\ntitle="Old One"\n'})
        lvs = {lv.name: lv for lv in core.scan(self.community)}
        for old, new in (("One", "Uno"), ("Old One", "Vieja")):
            self.names.rename(self.names.for_livery(lvs[old]), new)
        lvs = {lv.name: lv for lv in core.scan(self.community)}
        self.assertEqual(sorted(lvs), ["Uno", "Vieja"])
        lay = core.read_json(os.path.join(self.community, "my-liveries", "layout.json"))
        size = {e["path"]: e["size"] for e in lay["content"]}
        self.assertEqual(size[rel_n], os.path.getsize(os.path.join(self.community, "my-liveries", rel_n)))
        self.names.restore(self.names.for_livery(lvs["Vieja"]))      # the key didn't exist: removed again
        self.assertNotIn("ui_variation", core.read_text(os.path.join(self.community, "my-liveries", rel_o)))
        self.assertIn("Old One", {lv.name for lv in core.scan(self.community)})

    def test_update_drops_a_stale_rename(self):
        make_pkg(self.community, "acme-scenery")
        p = core.scan_packages(self.community)[0]
        self.names.rename(self.names.for_package(p), "Mine")
        make_pkg(self.community, "acme-scenery", version="2.0.0")    # the add-on updated
        p = core.scan_packages(self.community)[0]
        self.assertIsNone(self.names.for_package(p).original)


class LaunchTests(unittest.TestCase):
    """Launch MSFS, with synthetic settings; Steam and the programs are never really started."""

    def setUp(self):
        from unittest import mock
        from msfsmodmanager import companions, installers, launcher
        self.c, self.l, self.mock = companions, launcher, mock
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.running, self.busy, self.started = False, set(), []
        for obj, name, new in (
                (core, "CONFIG_HOME", tmp.name), (core, "SETTINGS_FILE", os.path.join(tmp.name, "s.json")),
                (core, "sim_running", lambda: self.running), (installers, "sandboxed", lambda: False),
                (companions, "_host_test", lambda *_: True),
                (companions, "is_running", lambda p: p.name in self.busy),
                (companions, "launch", lambda p: self.started.append(p.name))):
            patch = mock.patch.object(obj, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        core.save_settings(linux_programs=[{"name": n, "path": f"/apps/{n}"} for n in ("Off", "On", "Open")])
        companions.set_with_msfs("/apps/On", True)
        companions.set_with_msfs("/apps/Open", True)
        self.proc = mock.Mock(**{"poll.return_value": None})

    def test_off_by_default(self):
        self.assertEqual([p.with_msfs for p in self.c.linux_programs()], [False, True, True])
        self.c.set_with_msfs("/apps/On", False)
        self.assertEqual([p.with_msfs for p in self.c.linux_programs()], [False, False, True])

    def test_switched_on_programs_start_once_the_sim_runs(self):
        self.busy = {"Open"}
        launch = self.l.Launch(self.proc)
        self.assertEqual(launch.tick(), ("waiting", [], []))
        self.assertEqual(self.started, [])
        self.running = True
        self.assertEqual(launch.tick(), ("running", ["On"], []))
        self.assertEqual(self.started, ["On"])      # not the running one, nothing from exe.xml

    def test_program_that_fails_is_reported(self):
        def fail(p):
            raise OSError("gone")
        with self.mock.patch.object(self.c, "launch", fail):
            self.running = True
            self.assertEqual(self.l.Launch(self.proc).tick(), ("running", [], ["On: gone", "Open: gone"]))

    def test_timeout_and_failed_link(self):
        now = [0]
        launch = self.l.Launch(self.proc, timeout=60, clock=lambda: now[0])
        now[0] = 61
        self.assertEqual(launch.tick()[0], "timeout")
        self.proc.poll.return_value = 3
        self.assertEqual(self.l.Launch(self.proc).tick()[0], "failed")
        self.assertEqual(self.started, [])

    def test_profile_is_applied_first_and_failure_stops_the_launch(self):
        order = []
        with self.mock.patch.object(self.l, "open_steam", lambda: order.append("steam") or self.proc), \
             self.mock.patch.object(core, "apply_profile", lambda *_: order.append("profile") or (1, [])):
            self.assertEqual(self.l.begin("p")[1], (1, []))
        self.assertEqual(order, ["profile", "steam"])
        with self.mock.patch.object(self.l, "open_steam") as steam:
            with self.assertRaises(core.InstallError):      # no such profile
                self.l.begin("nope")
            self.running = True
            with self.assertRaises(core.InstallError):      # already running
                self.l.begin()
            steam.assert_not_called()

    def test_steam_command(self):
        self.assertEqual(self.l.steam_command(), ["xdg-open", "steam://rungameid/2537590"])
        from msfsmodmanager import installers
        with self.mock.patch.object(installers, "sandboxed", lambda: True):
            cmd = self.l.steam_command()
        self.assertEqual(cmd[:2], ["flatpak-spawn", "--host"])
        self.assertNotIn("--watch-bus", cmd)


class RunningProgramTests(unittest.TestCase):
    def test_is_running_matches_the_program_not_files_that_mention_it(self):
        import re
        from unittest import mock
        from msfsmodmanager import companions, installers
        prog = companions.LinuxProgram("T", "/a b/Tool (1).AppImage")
        with mock.patch.object(installers, "sandboxed", lambda: False), \
             mock.patch.object(companions.subprocess, "run") as run:
            run.return_value.returncode = 1
            self.assertFalse(companions.is_running(prog))
        pattern = run.call_args[0][0][-1].replace("[^ ]", r"[^ ]")
        for line, hit in (("/a b/Tool (1).AppImage", True), ("/a b/Tool (1).AppImage --x", True),
                          ("/bin/bash /a b/Tool (1).AppImage", True), ("vim /a b/Tool (1).AppImage", False)):
            self.assertEqual(bool(re.search(pattern, line)), hit, line)


class CompanionTests(unittest.TestCase):
    EXE_XML = ('<?xml version="1.0" encoding="Windows-1252"?>\r\n<SimBase.Document Type="SimConnect" version="1,0">'
               '<Descr>SimConnect</Descr><Filename>SimConnect.xml</Filename><Disabled>False</Disabled>'
               '<Launch.Addon><Name>Helper</Name><Disabled>False</Disabled>'
               '<Path>C:\\users\\steamuser\\AppData\\Local\\Helper\\Helper.exe</Path></Launch.Addon>'
               '</SimBase.Document>')

    def setUp(self):
        from msfsmodmanager import companions
        self.c = companions
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.drive = os.path.join(self.d, "pfx", "drive_c")
        self.roaming = os.path.join(self.drive, "users", "steamuser", "AppData", "Roaming", "MSFS")
        self.community = os.path.join(self.roaming, "Packages", "Community")
        os.makedirs(self.community)
        self._saved = (core.DATA_HOME, core._community_cache)
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community
        local = os.path.join(self.drive, "users", "steamuser", "AppData", "Local")
        for rel in ("Helper/Helper.exe", "Programs/cabinsim/CabinSim.exe", "Programs/cabinsim/Uninstall CabinSim.exe",
                    "Programs/cabinsim/resources/elevate.exe"):
            os.makedirs(os.path.dirname(os.path.join(local, rel)), exist_ok=True)
            open(os.path.join(local, rel), "w").close()
        self.cabinsim = os.path.join(local, "Programs", "cabinsim", "CabinSim.exe")
        with open(os.path.join(self.roaming, "exe.xml"), "w", newline="") as fh:
            fh.write(self.EXE_XML)

    def tearDown(self):
        core.DATA_HOME, core._community_cache = self._saved
        self.tmp.cleanup()

    def test_read_suggest_add_toggle_remove(self):
        (helper,) = self.c.read()
        self.assertEqual((helper.name, helper.enabled, helper.found), ("Helper", True, True))
        self.assertEqual(self.c.suggestions(), [("CabinSim", self.cabinsim)])
        win = self.c.add("CabinSim", self.cabinsim)
        self.assertEqual(win, "C:\\users\\steamuser\\AppData\\Local\\Programs\\cabinsim\\CabinSim.exe")
        with self.assertRaises(core.InstallError):
            self.c.add("again", self.cabinsim)
        self.c.set_enabled(0, False)
        progs = self.c.read()
        self.assertEqual([(p.name, p.enabled) for p in progs], [("Helper", False), ("CabinSim", True)])
        self.c.remove(0)
        self.assertEqual([p.name for p in self.c.read()], ["CabinSim"])
        raw = rb(os.path.join(self.roaming, "exe.xml"))
        self.assertTrue(raw.startswith(b'<?xml version="1.0" encoding="Windows-1252"?>'))
        self.assertIn(b'Type="SimConnect"', raw)
        self.assertEqual(rb(os.path.join(core.DATA_HOME, "backups", "exe.xml.original")), self.EXE_XML.encode())
        self.assertEqual(self.c.suggestions(), [])

    def test_launch_command_uses_the_sims_proton(self):
        self.c.add("CabinSim", self.cabinsim)
        prog = next(p for p in self.c.read() if p.name == "CabinSim")
        prog.args = "--minimized"
        cmd, cwd = self.c.launch_command(prog, how=("proton", "/steam/proton"))
        self.assertEqual(cwd, os.path.dirname(self.cabinsim))
        self.assertEqual(cmd[-4:], ["/steam/proton", "run", self.cabinsim, "--minimized"])
        self.assertIn(f"STEAM_COMPAT_DATA_PATH={os.path.join(self.d, 'pfx')[:-4]}", cmd[1])
        prog.path = "C:\\nowhere\\gone.exe"
        with self.assertRaises(core.InstallError):
            self.c.launch_command(prog, how=("proton", "/steam/proton"))

    def test_start_options(self):
        self.assertEqual(self.c.default_args(self.cabinsim), "")
        open(os.path.join(os.path.dirname(self.cabinsim), "LICENSE.electron.txt"), "w").close()
        self.assertEqual(self.c.default_args(self.cabinsim), "--no-sandbox --disable-gpu")
        self.c.add("CabinSim", self.cabinsim, "--no-sandbox")
        self.c.set_args(1, '--disable-gpu --dir="C:\\a b"')
        prog = self.c.read()[1]
        self.assertEqual(prog.args, '--disable-gpu --dir="C:\\a b"')
        cmd, _ = self.c.launch_command(prog, how=("proton", "/steam/proton"))
        self.assertEqual(cmd[-2:], ["--disable-gpu", "--dir=C:\\a b"])
        self.c.set_args(1, " ")
        self.assertEqual(self.c.read()[1].args, "")
        self.assertNotIn(b"CommandLine", rb(os.path.join(self.roaming, "exe.xml")))

    def test_linux_programs(self):
        from unittest import mock
        from msfsmodmanager import installers
        app = os.path.join(self.d, "Some Tool-x86_64.AppImage")
        open(app, "w").close()
        before = rb(os.path.join(self.roaming, "exe.xml"))
        with mock.patch.object(core, "CONFIG_HOME", self.d), \
             mock.patch.object(core, "SETTINGS_FILE", os.path.join(self.d, "settings.json")), \
             mock.patch.object(installers, "sandboxed", lambda: False):
            with self.assertRaises(core.InstallError):    # not executable
                self.c.add_linux(app)
            os.chmod(app, 0o755)
            self.assertEqual(self.c.add_linux(app), "Some Tool")
            with self.assertRaises(core.InstallError):    # twice
                self.c.add_linux(app)
            with self.assertRaises(core.InstallError):    # Windows program
                self.c.add_linux(self.cabinsim)
            (prog,) = self.c.linux_programs()
            self.assertEqual((prog.path, prog.found, prog.linux), (app, True, True))
            self.assertEqual(self.c.linux_command(prog), ([app], self.d))
            with mock.patch.object(installers, "sandboxed", lambda: True):
                cmd, _ = self.c.linux_command(prog)
            self.assertEqual(cmd[:2], ["flatpak-spawn", "--host"])
            self.assertNotIn("--watch-bus", cmd)
            self.c.remove_linux(app)
            self.assertEqual(self.c.linux_programs(), [])
        self.assertEqual(rb(os.path.join(self.roaming, "exe.xml")), before)

    def test_document_portal_path_is_resolved(self):
        from unittest import mock
        doc = "/run/user/1000/doc/abc123/Tool.AppImage"
        with mock.patch.object(os, "getxattr", lambda *_: b"/home/x/Apps/Tool.AppImage"):
            self.assertEqual(self.c.host_path(doc), "/home/x/Apps/Tool.AppImage")
        with mock.patch.object(os, "getxattr", side_effect=OSError), \
             mock.patch.object(self.c, "_portal_host_path", lambda _id: b""):
            with self.assertRaises(core.InstallError):
                self.c.host_path(doc)
        self.assertEqual(self.c.host_path("/home/x/Tool"), "/home/x/Tool")

    def test_no_exe_xml_yet(self):
        os.remove(os.path.join(self.roaming, "exe.xml"))
        self.assertEqual(self.c.read(), [])
        self.c.add("", self.cabinsim)
        (p,) = self.c.read()
        self.assertEqual(p.name, "CabinSim")
        with self.assertRaises(core.InstallError):
            self.c.add("x", os.path.join(self.d, "elsewhere.exe"))


def livery_files(aircraft, name, reg):
    return {f"SimObjects/Airplanes/{aircraft}/liveries/me/{name}/livery.cfg":
            f'[GENERAL]\nname="{name}"\n[FLTSIM.0]\natc_id="{reg}"\n'}


def zip_livery(path, name, version, aircraft, reg):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{name}/manifest.json", json.dumps({"title": name, "package_version": version}))
        for rel, text in livery_files(aircraft, reg, reg).items():
            zf.writestr(f"{name}/{rel}", text)
        zf.writestr(f"{name}/layout.json", json.dumps({"content": []}))


class Community2024Tests(unittest.TestCase):
    """The second add-on folder MSFS 2024 reads since Sim Update 4 (2024-only add-ons)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.packages = os.path.join(self.d, "Packages")
        self.community = os.path.join(self.packages, "Community")
        self.c24 = os.path.join(self.packages, "Community2024")
        os.makedirs(self.community)
        os.makedirs(self.c24)
        self._saved = (core.CONFIG_HOME, core.SETTINGS_FILE, core.DATA_HOME, core._community_cache, core.trash)
        core.CONFIG_HOME = os.path.join(self.d, "config")
        core.SETTINGS_FILE = os.path.join(core.CONFIG_HOME, "settings.json")
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community
        self.trashed = []
        core.trash = lambda p: (self.trashed.append(p), shutil.rmtree(p))
        self.log = lambda *_: None

    def tearDown(self):
        (core.CONFIG_HOME, core.SETTINGS_FILE, core.DATA_HOME, core._community_cache, core.trash) = self._saved
        self.tmp.cleanup()

    def test_path_follows_community_and_a_chosen_folder(self):
        self.assertEqual(core.community2024_path(self.community), self.c24)
        self.assertEqual(core.community2024_path(), self.c24)
        other = os.path.join(self.d, "Elsewhere", "Packages", "Community")
        os.makedirs(other)
        core.save_settings(community_path=other)
        self.assertEqual(core.community2024_path(core.community_path(refresh=True)),
                         os.path.join(self.d, "Elsewhere", "Packages", "Community2024"))
        self.assertTrue(core.is_2024_folder(self.c24 + "/"))
        self.assertTrue(core.is_2024_folder(core.disabled_path(self.c24)))
        self.assertFalse(core.is_2024_folder(self.community))
        self.assertEqual(core.disabled_path(self.c24), os.path.join(self.packages, "Community2024-disabled"))
        self.assertEqual(core.disabled_path(self.community), os.path.join(self.packages, "Community-disabled"))

    def test_scans_both_folders_and_tags_2024_only(self):
        make_pkg(self.community, "shared-livery", extra_files=livery_files("JET", "Shared", "N1"))
        make_pkg(self.c24, "new-livery", extra_files=livery_files("JET", "New", "N2"))
        make_pkg(core.disabled_path(self.c24), "off-livery", extra_files=livery_files("JET", "Off", "N3"))
        make_pkg(self.c24, "new-scenery")
        self.assertEqual({lv.name: lv.only2024 for lv in core.scan(self.community)},
                         {"Shared": False, "New": True})
        self.assertEqual({lv.name: (lv.only2024, lv.enabled) for lv in core.scan_all(self.community)},
                         {"Shared": (False, True), "New": (True, True), "Off": (True, False)})
        lv = next(lv for lv in core.scan(self.community) if lv.name == "New")
        self.assertEqual(lv.pkg_path, os.path.join(self.c24, "new-livery"))
        pk = {p.name: (p.only2024, p.enabled, p.category, p.liveries) for p in core.scan_packages(self.community)}
        self.assertEqual(pk, {"shared-livery": (False, True, "Liveries", 1),
                              "new-livery": (True, True, "Liveries", 1),
                              "off-livery": (True, False, "Liveries", 1),
                              "new-scenery": (True, True, "Utilities & Mods", 0)})
        self.assertEqual(core.find_package("off-livery", self.community),
                         os.path.join(core.disabled_path(self.c24), "off-livery"))

    def test_same_name_in_both_folders_is_kept_apart(self):
        make_pkg(self.community, "twin", extra_files=livery_files("JET", "A", "N1"))
        make_pkg(self.c24, "twin", extra_files=livery_files("JET", "B", "N2"))
        make_pkg(self.c24, "twin2", extra_files=livery_files("JET", "C", "N3"))
        counts = {(p.name, p.only2024): p.liveries for p in core.scan_packages(self.community)}
        self.assertEqual(counts, {("twin", False): 1, ("twin", True): 1, ("twin2", True): 1})

    def test_switch_off_and_on_returns_to_community2024(self):
        make_pkg(self.c24, "mod24")
        make_pkg(self.community, "mod")
        for p in core.scan_packages(self.community):
            core.set_enabled(p, False, self.community)
        self.assertTrue(os.path.isdir(os.path.join(self.packages, "Community2024-disabled", "mod24")))
        self.assertTrue(os.path.isdir(os.path.join(self.packages, "Community-disabled", "mod")))
        self.assertEqual(os.listdir(self.c24), [])
        for p in core.scan_packages(self.community):
            self.assertFalse(p.enabled)
            core.set_enabled(p, True, self.community)
        self.assertTrue(os.path.isdir(os.path.join(self.c24, "mod24")))
        self.assertTrue(os.path.isdir(os.path.join(self.community, "mod")))

    def test_profile_brings_2024_add_on_back_to_its_folder(self):
        make_pkg(self.c24, "mod24")
        core.save_profile("on", core.scan_packages(self.community))
        core.set_enabled(core.scan_packages(self.community)[0], False, self.community)
        self.assertEqual(core.apply_profile("on", self.community), (1, []))
        self.assertTrue(os.path.isdir(os.path.join(self.c24, "mod24")))

    def test_new_installs_go_to_community_updates_stay_in_community2024(self):
        z = os.path.join(self.d, "fresh.zip")
        zip_pkg(z, "fresh", "1.0")
        (out,) = core.install(z, community=self.community, log=self.log)
        self.assertEqual(out, os.path.join(self.community, "fresh"))
        make_pkg(self.c24, "mod24", version="1.0.0")
        z = os.path.join(self.d, "mod24.zip")
        zip_pkg(z, "mod24", "1.1.0")
        with self.assertRaises(core.AlreadyInstalled) as cm:
            core.install(z, community=self.community, log=self.log)
        self.assertEqual(cm.exception.change, "newer")
        (out,) = core.install(z, community=self.community, replace=True, log=self.log)
        self.assertEqual(out, os.path.join(self.c24, "mod24"))
        self.assertEqual(core.package_version(out), "1.1.0")
        self.assertFalse(os.path.exists(os.path.join(self.community, "mod24")))

    def test_update_of_switched_off_2024_add_on_stays_off(self):
        make_pkg(core.disabled_path(self.c24), "mod24", version="1.0.0")
        z = os.path.join(self.d, "mod24.zip")
        zip_pkg(z, "mod24", "2.0.0")
        (out,) = core.install(z, community=self.community, replace=True, log=self.log)
        self.assertEqual(out, os.path.join(core.disabled_path(self.c24), "mod24"))
        p = core.scan_packages(self.community)[0]
        self.assertEqual((p.version, p.enabled, p.only2024), ("2.0.0", False, True))

    def test_same_livery_in_community2024_is_found_and_replaced(self):
        old = make_pkg(self.c24, "old-n123", extra_files=livery_files("JET", "Old", "N123"))
        z = os.path.join(self.d, "new.zip")
        zip_livery(z, "new-n123", "1.0", "JET", "N123")
        with self.assertRaises(core.AlreadyInstalled) as cm:
            core.install(z, community=self.community, log=self.log)
        self.assertEqual(cm.exception.names, ["old-n123"])
        core.install(z, community=self.community, replace=True, log=self.log)
        self.assertEqual(self.trashed, [old])
        self.assertTrue(os.path.isdir(os.path.join(self.community, "new-n123")))

    def test_remove_livery_and_package_from_community2024_with_undo(self):
        pkg = make_pkg(self.c24, "pack", extra_files={**livery_files("JET", "A", "N1"),
                                                     **livery_files("JET", "B", "N2")})
        a = next(lv for lv in core.scan(self.community) if lv.name == "A")
        r = core.remove(a, self.community)
        self.assertEqual([lv.name for lv in core.scan(self.community)], ["B"])
        self.assertEqual(core.layout_problems(pkg), [])
        r.undo()
        self.assertEqual(sorted(lv.name for lv in core.scan(self.community)), ["A", "B"])
        r = core.remove_package(core.scan_packages(self.community)[0], self.community)
        self.assertFalse(os.path.exists(pkg))
        r.undo()
        self.assertTrue(os.path.isdir(pkg))

    def test_rename_livery_in_community2024(self):
        from msfsmodmanager import names
        make_pkg(self.c24, "liv24", extra_files=livery_files("JET", "Old Name", "N1"))
        lv = core.scan(self.community)[0]
        subject = names.for_livery(lv, self.community)
        self.assertEqual(subject.pkg_root, os.path.join(self.c24, "liv24"))
        names.rename(subject, "New Name")
        self.assertEqual(core.scan(self.community)[0].name, "New Name")

    def test_aircraft_and_storage_see_community2024(self):
        from msfsmodmanager import aircraft, storage
        make_pkg(self.c24, "jet24", extra_files={"SimObjects/Airplanes/JET24/aircraft.cfg": "[GENERAL]\n",
                                                 **livery_files("JET24", "House", "N9")})
        (a,) = aircraft.installed_aircraft(community=self.community)
        self.assertTrue(a.package.only2024)
        rep = storage.scan(community=self.community)
        item = next(i for i in rep.items if i.package == "jet24")
        self.assertEqual((item.only2024, item.path), (True, os.path.join(self.c24, "jet24")))

    def test_no_community2024_folder_is_fine(self):
        os.rmdir(self.c24)
        make_pkg(self.community, "mod")
        self.assertEqual([p.name for p in core.scan_packages(self.community)], ["mod"])
        self.assertEqual(core.scan(self.community), [])
        core.set_enabled(core.scan_packages(self.community)[0], False, self.community)
        self.assertFalse(os.path.exists(self.c24))

@unittest.skipUnless(__import__("importlib").util.find_spec("gi"), "needs PyGObject")
class PictureTests(unittest.TestCase):
    def setUp(self):
        from msfsmodmanager import pictures
        self.pictures = pictures
        from gi.repository import GdkPixbuf
        self.GdkPixbuf = GdkPixbuf
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self._saved = (core.DATA_HOME, core._community_cache)
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community

    def tearDown(self):
        core.DATA_HOME, core._community_cache = self._saved
        self.tmp.cleanup()

    def png(self, path, w, h, rgb=(200, 30, 30)):
        pb = self.GdkPixbuf.Pixbuf.new(self.GdkPixbuf.Colorspace.RGB, False, 8, w, h)
        pb.fill((rgb[0] << 24) | (rgb[1] << 16) | (rgb[2] << 8) | 0xFF)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pb.savev(path, "png", [], [])
        return path

    def livery(self):
        liv = "SimObjects/Airplanes/MyPlane/liveries/me/N1"
        pkg = make_pkg(self.community, "my-livery", extra_files={
            f"{liv}/livery.cfg": '[GENERAL]\nname="N1"\n[FLTSIM.0]\natc_id="N1"\n'})
        self.png(os.path.join(pkg, liv, "thumbnail", "thumbnail.png"), 600, 300)
        core.write_layout(pkg)
        return pkg, next(lv for lv in core.scan(self.community) if lv.package == "my-livery")

    def test_apply_own_image_then_restore(self):
        pkg, lv = self.livery()
        before = rb(lv.thumbnail)
        own = self.pictures.add_own_image(lv, self.png(os.path.join(self.d, "mine.png"), 1600, 1600, (10, 200, 10)))
        self.assertIn((own, "Your image"), self.pictures.choices(lv))
        self.assertIn("cropped", self.pictures.crop_note(own))
        self.pictures.apply(lv, own)
        tdir = os.path.join(lv.path, "thumbnail")
        sizes = {f: self.GdkPixbuf.Pixbuf.get_file_info(os.path.join(tdir, f))[1:] for f in os.listdir(tdir)}
        self.assertEqual(sizes, {"thumbnail.png": (720, 344), "thumbnail_button.png": (830, 260),
                                 "thumbnail_side.png": (930, 340)})
        self.assertEqual(core.layout_problems(pkg), [])
        self.assertTrue(self.pictures.has_custom(lv))
        self.pictures.restore(lv)
        self.assertEqual(sorted(os.listdir(tdir)), ["thumbnail.png"])
        self.assertEqual(rb(lv.thumbnail), before)
        self.assertEqual(core.layout_problems(pkg), [])
        self.assertFalse(self.pictures.has_custom(lv))

    def test_livery_picture_in_community2024(self):
        c24 = os.path.join(self.d, "Packages", "Community2024")
        liv = "SimObjects/Airplanes/MyPlane/liveries/me/N2"
        pkg = make_pkg(c24, "livery24", extra_files={
            f"{liv}/livery.cfg": '[GENERAL]\nname="N2"\n[FLTSIM.0]\natc_id="N2"\n'})
        self.png(os.path.join(pkg, liv, "thumbnail", "thumbnail.png"), 600, 300)
        core.write_layout(pkg)
        lv = core.scan(self.community)[0]
        before = rb(lv.thumbnail)
        self.assertEqual(self.pictures._key(lv), os.path.join("livery24", core.slug(liv)))
        own = self.pictures.add_own_image(lv, self.png(os.path.join(self.d, "mine.png"), 1600, 1600))
        self.pictures.apply(lv, own)
        self.assertEqual(core.layout_problems(pkg), [])
        self.assertTrue(self.pictures.has_custom(lv))
        self.pictures.restore(lv)
        self.assertEqual(rb(lv.thumbnail), before)
        self.assertEqual(core.layout_problems(pkg), [])

    def test_aircraft_picture_2020_style(self):
        cfg = '[FLTSIM.0]\ntitle="A"\ntexture=""\n\n[FLTSIM.1]\ntitle="B"\ntexture="red"\n'
        pkg = make_pkg(self.community, "my-aircraft", extra_files={"SimObjects/Airplanes/MyJet/aircraft.cfg": cfg,
                                                                   "SimObjects/Airplanes/MyJet2/aircraft.cfg": cfg})
        ci = self.png(os.path.join(pkg, "ContentInfo", "my-aircraft", "Thumbnail.jpg"), 412, 170)
        main = self.png(os.path.join(pkg, "SimObjects", "Airplanes", "MyJet", "texture", "thumbnail.jpg"), 1618, 582)
        red = self.png(os.path.join(pkg, "SimObjects", "Airplanes", "MyJet", "texture.red", "thumbnail.jpg"), 1618, 582)
        main2 = self.png(os.path.join(pkg, "SimObjects", "Airplanes", "MyJet2", "texture", "thumbnail.jpg"),
                         1618, 582, (20, 20, 20))   # same file name as MyJet's, different picture
        core.write_layout(pkg)
        package = next(p for p in core.scan_packages(self.community) if p.name == "my-aircraft")
        subject = self.pictures.AircraftPicture(package, core.scan(self.community))
        self.assertEqual([t[0] for t in subject.targets], [ci, main, main2])   # not the second livery
        self.assertIn((red, "From the aircraft"), self.pictures.choices(subject))
        before = rb(main), rb(red), rb(main2)
        own = self.pictures.add_own_image(subject, self.png(os.path.join(self.d, "mine.png"), 1000, 400, (0, 0, 250)))
        self.pictures.apply(subject, own)
        self.assertNotEqual(rb(main), before[0])
        self.assertEqual(rb(red), before[1])
        self.assertEqual(self.GdkPixbuf.Pixbuf.get_file_info(ci)[1:], (412, 170))
        self.assertEqual(core.layout_problems(pkg), [])
        self.pictures.restore(subject)
        self.assertEqual((rb(main), rb(red), rb(main2)), before)   # each its own original back
        self.assertEqual(core.layout_problems(pkg), [])

    def test_scenery_without_a_picture_gets_one_and_restore_removes_it(self):
        pkg = make_pkg(self.community, "acme-airport-kxyz")
        p = next(p for p in core.scan_packages(self.community) if p.name == "acme-airport-kxyz")
        self.assertEqual(p.thumbnail, "")
        subj = self.pictures.AircraftPicture(p)
        thumb = os.path.join(pkg, "ContentInfo", "acme-airport-kxyz", "Thumbnail.jpg")
        self.assertEqual([t[0] for t in subj.targets], [thumb])
        self.pictures.apply(subj, self.png(os.path.join(self.d, "shot.png"), 1920, 1080))
        self.assertEqual(self.GdkPixbuf.Pixbuf.get_file_info(thumb)[1:], (412, 170))
        lay = {e["path"] for e in core.read_json(os.path.join(pkg, "layout.json"))["content"]}
        self.assertIn("ContentInfo/acme-airport-kxyz/Thumbnail.jpg", lay)
        p = next(p for p in core.scan_packages(self.community) if p.name == "acme-airport-kxyz")
        self.assertEqual(p.thumbnail, thumb)
        self.pictures.restore(self.pictures.AircraftPicture(p))
        self.assertFalse(os.path.exists(thumb))
        lay = {e["path"] for e in core.read_json(os.path.join(pkg, "layout.json"))["content"]}
        self.assertNotIn("ContentInfo/acme-airport-kxyz/Thumbnail.jpg", lay)

    def test_single_livery_package_picture(self):
        pkg, lv = self.livery()
        ci = self.png(os.path.join(pkg, "ContentInfo", "my-livery", "Thumbnail.jpg"), 412, 170)
        core.write_layout(pkg)
        lv.extra["package_thumb"] = ci
        before = rb(ci)
        own = self.pictures.add_own_image(lv, self.png(os.path.join(self.d, "mine.png"), 900, 500, (9, 9, 9)))
        self.pictures.apply(lv, own)
        self.assertNotEqual(rb(ci), before)
        self.assertEqual(self.GdkPixbuf.Pixbuf.get_file_info(ci)[1:], (412, 170))
        lv.extra.pop("package_thumb")       # restore follows what was changed, not what's asked now
        self.pictures.restore(lv)
        self.assertEqual(rb(ci), before)
        self.assertEqual(core.layout_problems(pkg), [])

    def test_download_images_kept_as_choices(self):
        pkg, lv = self.livery()
        root = os.path.join(self.d, "download")
        self.png(os.path.join(root, "screenshots", "shot1.png"), 1920, 1080)
        self.png(os.path.join(root, "tiny.png"), 32, 32)
        self.pictures.keep_download_images(root, [], [pkg])
        labels = [l for _, l in self.pictures.choices(lv)]
        self.assertEqual(labels.count("From the download"), 1)

    def test_builtin_livery_is_refused(self):
        _, lv = self.livery()
        lv.builtin = True
        with self.assertRaises(core.InstallError):
            self.pictures.apply(lv, lv.thumbnail)



def make_bgl(path, airports, junk_record=True):
    """Minimal BGL with one airport section. airports: [(ICAO, name, record id 0x56 or 0x113)]."""
    from msfsmodmanager.airports import encode_ident
    recs = b""
    for icao, name, rid in airports:
        ident_at, shift, fixed = {0x56: (0x28, 5, 0x44), 0x113: (0x4C, 6, 0x5C)}[rid]
        body = bytearray(fixed)
        struct.pack_into("<I", body, ident_at, (encode_ident(icao) << shift) | 1)
        other = struct.pack("<HI", 0x33, 12) + bytes(6)                  # some subrecord first
        raw = name.encode() + b"\0"
        sub = other + struct.pack("<HI", 0x19, 6 + len(raw)) + raw
        rec = body + sub
        struct.pack_into("<HI", rec, 0, rid, len(rec))
        recs += bytes(rec)
    if junk_record:                                                       # not an airport (e.g. 0xE8)
        recs += struct.pack("<HI", 0xE8, 16) + bytes(10)
    nrec = len(airports) + junk_record
    head = bytearray(0x38)
    head[:4] = b"\x01\x02\x92\x19"
    struct.pack_into("<I", head, 4, 0x38)
    struct.pack_into("<I", head, 0x14, 2)
    sec_off = 0x38 + 40
    rec_off = sec_off + 16
    table = struct.pack("<5I", 0x65, 1, 0, 0, 0)                          # an unrelated section
    table += struct.pack("<5I", 0x03, 1, 1, sec_off, 16)
    sub = struct.pack("<4I", 0x1234, nrec, rec_off, len(recs))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(bytes(head) + table + sub + recs)


def make_airport_pkg(parent, name, airports, title=None, bgl="scenery/world/airport.bgl"):
    pkg = make_pkg(parent, name, extra_files={"scenery/readme.txt": "x"})
    with open(os.path.join(pkg, "manifest.json"), "w") as fh:
        json.dump({"title": title or name, "content_type": "SCENERY", "package_version": "1.0.0"}, fh)
    if airports is not None:
        make_bgl(os.path.join(pkg, bgl), airports)
    return pkg


class AirportTests(unittest.TestCase):
    """Duplicate airports: ICAO codes from BGL airport records, conflicts between enabled add-ons."""

    def setUp(self):
        from msfsmodmanager import airports
        self.airports = airports
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.packages = os.path.join(self.d, "Packages")
        self.community = os.path.join(self.packages, "Community")
        self.c24 = os.path.join(self.packages, "Community2024")
        os.makedirs(self.community)
        os.makedirs(self.c24)
        self._saved = (core.CONFIG_HOME, core.SETTINGS_FILE, core.DATA_HOME, core._community_cache,
                       airports.CACHE_FILE, airports._cache)
        core.CONFIG_HOME = os.path.join(self.d, "config")
        core.SETTINGS_FILE = os.path.join(core.CONFIG_HOME, "settings.json")
        core.DATA_HOME = os.path.join(self.d, "data")
        core._community_cache = self.community
        airports.CACHE_FILE = os.path.join(self.d, "cache", "airports.json")
        airports._cache = None

    def tearDown(self):
        (core.CONFIG_HOME, core.SETTINGS_FILE, core.DATA_HOME, core._community_cache,
         self.airports.CACHE_FILE, self.airports._cache) = self._saved
        self.tmp.cleanup()

    def test_reads_icao_and_name_from_both_record_kinds(self):
        bgl = os.path.join(self.d, "x.bgl")
        make_bgl(bgl, [("LIPZ", "Marco Polo", 0x113), ("K1G4", "Grand Canyon West", 0x56)])
        self.assertEqual(self.airports.bgl_airports(bgl), {"LIPZ": "Marco Polo", "K1G4": "Grand Canyon West"})

    def test_bad_files_give_nothing(self):
        for i, data in enumerate((b"", b"not a bgl at all", b"\x01\x02\x92\x19" + b"\xff" * 80)):
            path = os.path.join(self.d, f"bad{i}.bgl")
            with open(path, "wb") as fh:
                fh.write(data)
            self.assertEqual(self.airports.bgl_airports(path), {})
        good = os.path.join(self.d, "good.bgl")
        make_bgl(good, [("EGLL", "Heathrow", 0x56)])
        with open(good, "r+b") as fh:                  # cut off in the middle of the record
            fh.truncate(os.path.getsize(good) - 40)
        self.assertLessEqual(set(self.airports.bgl_airports(good)), {"EGLL"})

    def test_package_airports_bgl_wins_and_name_fallback(self):
        a = make_airport_pkg(self.community, "acme-airport-lipz-venice", [("LIPZ", "Venice", 0x113)])
        self.assertEqual(self.airports.package_airports(a), {"LIPZ": "Venice"})
        # BGLs without an airport record (landmarks): nothing, even with an ICAO-looking name
        b = make_airport_pkg(self.community, "acme-airport-kpit-bridges", [], title="KPIT bridges")
        self.assertEqual(self.airports.package_airports(b), {})
        # no BGL at all (Store packages keep theirs in .fsarchive): folder name and title
        c = make_airport_pkg(self.community, "bredok-kpit", None, title="KPIT Pittsburgh International Airport")
        self.assertEqual(self.airports.package_airports(c, "KPIT Pittsburgh International Airport", "SCENERY"),
                         {"KPIT": ""})
        self.assertEqual(self.airports.icao_from_names("someone-airport-egll-heathrow"), ["EGLL"])
        self.assertEqual(self.airports.icao_from_names("x-pack", "MEGA PACK of HDR Clouds", "SCENERY"), [])
        self.assertEqual(self.airports.icao_from_names("liveries", "KLM PACK", "LIVERY"), [])

    def test_cache_follows_changes(self):
        pkg = make_airport_pkg(self.community, "acme-airport-lipz", [("LIPZ", "Venice", 0x56)])
        self.assertEqual(self.airports.package_airports(pkg), {"LIPZ": "Venice"})
        self.airports.save_cache()
        self.airports._cache = None                     # a new start reads the file
        self.assertEqual(self.airports.package_airports(pkg), {"LIPZ": "Venice"})
        make_bgl(os.path.join(pkg, "scenery", "world", "airport.bgl"), [("LIPH", "Treviso", 0x56)])
        os.utime(os.path.join(pkg, "layout.json"), (1, 1))     # an update rewrites layout.json
        self.assertEqual(self.airports.package_airports(pkg), {"LIPH": "Treviso"})

    def test_conflicts_between_enabled_community_add_ons(self):
        make_airport_pkg(self.community, "acme-airport-lipz", [("LIPZ", "Venice", 0x113)])
        make_airport_pkg(self.c24, "other-airport-lipz", [("LIPZ", "", 0x56), ("LIPH", "", 0x56)])
        make_airport_pkg(self.community, "acme-airport-liph", [("LIPH", "Treviso", 0x56)])
        make_airport_pkg(self.community, "solo-airport-egll", [("EGLL", "Heathrow", 0x56)])
        make_pkg(self.community, "some-livery", extra_files={"SimObjects/Airplanes/X/livery.cfg": "x"})
        pk = core.scan_packages(self.community)
        conflicts = self.airports.find_conflicts(pk)
        self.assertEqual([c.icao for c in conflicts], ["LIPH", "LIPZ"])
        lipz = conflicts[1]
        self.assertEqual(lipz.name, "Venice")
        self.assertEqual(sorted(p.name for p in lipz.packages), ["acme-airport-lipz", "other-airport-lipz"])
        by_path = self.airports.conflicts_by_path(conflicts)
        self.assertEqual(len(by_path[os.path.join(self.c24, "other-airport-lipz")]), 2)
        # keep one: switching the other off (the normal on/off move) ends the conflict
        other = next(p for p in lipz.packages if p.name == "other-airport-lipz")
        core.set_enabled(other, False)
        self.assertEqual(self.airports.find_conflicts(core.scan_packages(self.community)), [])

    def test_no_conflicts_no_warnings(self):
        make_airport_pkg(self.community, "acme-airport-lipz", [("LIPZ", "Venice", 0x113)])
        make_airport_pkg(self.community, "acme-airport-liph", [("LIPH", "Treviso", 0x56)])
        self.assertEqual(self.airports.find_conflicts(core.scan_packages(self.community)), [])

    def test_conflict_with_msfs_store_copy(self):
        from msfsmodmanager import store
        prof = os.path.join(self.d, "SomeProfile")
        os.makedirs(prof)
        with open(os.path.join(prof, "Content.xml"), "w") as fh:
            fh.write('<Packages>\n<Package name="fs24-bredok-kpit" active="Activated"/>\n'
                     '<Package name="fs24-acme-airport-egll-heathrow" active="Activated"/>\n'
                     '<Package name="fs24-acme-airport-lipz" active="UserDisabled"/>\n'
                     '<Package name="fs24-asobo-airport-klax" active="Activated"/>\n</Packages>')
        off = os.path.join(self.packages, "Official2024", "Steam", "bredok-kpit")
        os.makedirs(os.path.join(off, "scenery"))
        with open(os.path.join(off, "scenery", "x.fsarchive"), "wb") as fh:
            fh.write(b"encrypted")
        with open(os.path.join(off, "manifest.json"), "w") as fh:
            json.dump({"title": "KPIT Pittsburgh International Airport", "manufacturer": "Bredok",
                       "content_type": "SCENERY", "export_type": "Marketplace"}, fh)
        make_airport_pkg(self.community, "free-kpit", [("KPIT", "Pittsburgh Intl", 0x56)])
        make_airport_pkg(self.community, "free-egll", [("EGLL", "Heathrow", 0x56)])
        make_airport_pkg(self.community, "free-lipz", [("LIPZ", "Venice", 0x56)])    # Store copy is off
        make_airport_pkg(self.community, "free-klax", [("KLAX", "Los Angeles", 0x56)])  # stock: ignored
        conflicts = self.airports.find_conflicts(core.scan_packages(self.community), store.store_addons(self.community))
        self.assertEqual([(c.icao, [p.name for p in c.packages], [i.id for i in c.store]) for c in conflicts],
                         [("EGLL", ["free-egll"], ["acme-airport-egll-heathrow"]),
                          ("KPIT", ["free-kpit"], ["bredok-kpit"])])
        self.assertEqual(conflicts[1].name, "Pittsburgh Intl")


class HostCommandTests(unittest.TestCase):
    def test_flatpak_host_programs_get_the_desktop_environment(self):
        import subprocess
        from unittest import mock
        from msfsmodmanager import installers
        with mock.patch.object(installers, "sandboxed", return_value=True):
            cmd = installers.host_cmd(["sh", "-c", 'echo "$DISPLAY|$XAUTHORITY|$SECRET|$1"', "x", "a b; $HOME"])
        self.assertEqual(cmd[:3], ["flatpak-spawn", "--host", "--watch-bus"])
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "systemctl")
            with open(fake, "w") as fh:
                fh.write("#!/bin/sh\necho DISPLAY=:0\necho XAUTHORITY=/run/x_1\necho SECRET=no\n")
            os.chmod(fake, 0o755)
            env = {"PATH": d + ":/usr/bin:/bin"}
            run = lambda e: subprocess.run(cmd[4:], env=e, capture_output=True, text=True).stdout.strip()
            self.assertEqual(run(env), ":0|/run/x_1||a b; $HOME")
            self.assertEqual(run({**env, "DISPLAY": ":5"}), ":5|/run/x_1||a b; $HOME")   # kept if set


class HelpTests(unittest.TestCase):
    def test_inline_markdown(self):
        from msfsmodmanager import help as helpdoc
        self.assertEqual(helpdoc.inline("runs *alongside* it, 2*3*4, **b**, `a*b*c` <x>"),
                         "runs <i>alongside</i> it, 2*3*4, <b>b</b>, <tt>a*b*c</tt> &lt;x&gt;")

    def test_guide_has_no_leftover_markdown(self):
        import re
        from msfsmodmanager import help as helpdoc
        _title, intro, sections = helpdoc.load()
        blocks = intro + [b for _n, bl in sections for b in bl]
        for kind, val in blocks:
            if kind == "code":
                continue
            text = re.sub(r"<tt>.*?</tt>", "", val[1] if kind == "li" else val)
            self.assertNotRegex(text, r"\*|`|\]\(", text)

if __name__ == "__main__":
    unittest.main()
