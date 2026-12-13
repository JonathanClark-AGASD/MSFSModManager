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


if __name__ == "__main__":
    unittest.main()
