"""Noticing a sim update: a made-up Steam library with a tiny pretend program file."""
import _sandbox  # noqa: F401
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import core, simupdate as u  # noqa: E402


def program(major, minor, build, patch=0):
    """The least of a Windows program: headers and a resource section with its version."""
    pe = 128
    head = bytearray(1024)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 60, pe)
    head[pe:pe + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", head, pe + 4, 0x8664, 2, 0, 0, 0, 240, 0)
    for i, (name, size, start) in enumerate(((b".text", 16, 1024), (b".rsrc", 64, 1040))):
        struct.pack_into("<8sIIII", head, pe + 24 + 240 + 40 * i, name, 0, 0, size, start)
    return bytes(head) + b"\0" * 16 + (b"\0" * 8 + struct.pack("<IIHHHH", 0xFEEF04BD, 0x10000, minor, major, patch, build)
                                       ).ljust(64, b"\0")


class Update(unittest.TestCase):
    def setUp(self):
        self.lib = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.lib)
        self.exe = os.path.join(self.lib, "steamapps", "common", "MSFS2024", u.EXE)
        os.makedirs(os.path.dirname(self.exe))
        self.record()
        self.sim(1, 9, 37)
        p = mock.patch.object(core, "steam_libraries", lambda: [self.lib])
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: os.path.exists(u._file()) and os.remove(u._file()))

    def record(self, flags=4, build=100, target=0, folder="MSFS2024"):
        with open(os.path.join(self.lib, "steamapps", f"appmanifest_{core.STEAM_APPID}.acf"), "w") as fh:
            fh.write(f'"AppState"\n{{\n\t"StateFlags"\t\t"{flags}"\n\t"installdir"\t\t"{folder}"\n\t"buildid"\t\t"{build}"\n'
                     f'\t"TargetBuildID"\t\t"{target}"\n}}\n')

    def sim(self, *version):
        with open(self.exe, "wb") as fh:
            fh.write(program(*version))
        self.clock = getattr(self, "clock", 1_700_000_000) + 60
        os.utime(self.exe, (self.clock, self.clock))

    def test_first_look_is_no_news(self):
        st = u.status()
        self.assertEqual((st.version, st.before, st.waiting), ("1.9.37.0", "", False))
        self.assertEqual(u.status(), st)

    def test_update_until_dealt_with(self):
        u.status()
        self.sim(1, 9, 38)
        self.assertEqual((u.status().version, u.status().before, u.status().told), ("1.9.38.0", "1.9.37.0", False))
        u.told()
        self.assertEqual((u.status().before, u.status().told), ("1.9.37.0", True))
        self.sim(1, 10, 2)                                  # another one before the first was looked at
        self.assertEqual((u.status().version, u.status().before, u.status().told), ("1.10.2.0", "1.9.37.0", False))
        u.dealt_with()
        self.assertEqual(u.status().before, "")
        u.dealt_with()

    def test_taken_back(self):
        u.status()
        self.sim(1, 9, 38)
        u.status()
        self.sim(1, 9, 37)
        self.assertEqual(u.status().before, "")

    def test_same_version_reinstalled(self):
        u.status()
        self.sim(1, 9, 37)
        self.assertEqual(u.status().before, "")

    def test_waiting(self):
        for flags, target, want in ((4, 0, False), (6, 0, True), (4, 101, True), (4, 100, False), (1026, 101, True)):
            self.record(flags, 100, target)
            self.assertEqual(u.status().waiting, want, (flags, target))

    def test_unreadable(self):
        u.status()
        for junk in (b"", b"MZ", b"MZ" + b"\xff" * 200, program(1, 9, 38)[:1050], b"\0" * 5000):
            with open(self.exe, "wb") as fh:
                fh.write(junk)
            self.assertEqual((u.status().version, u.status().before), ("", ""))
        self.sim(1, 9, 38)                                  # a half-written file in between isn't an update
        self.assertEqual(u.status().before, "1.9.37.0")
        os.remove(self.exe)
        self.assertEqual(u.status().version, "")

    def test_no_steam_or_odd_record(self):
        self.record(folder="..")
        self.assertEqual(u.status(), u.Status())
        with mock.patch.object(core, "steam_libraries", lambda: []):
            self.assertEqual(u.status(), u.Status())

    def test_damaged_memory(self):
        for bad in ("[]", '{"version": 3, "before": [], "told": "x"}', "{"):
            os.makedirs(core.DATA_HOME, exist_ok=True)
            with open(u._file(), "w") as fh:
                fh.write(bad)
            self.assertEqual(u.status().before, "")


if __name__ == "__main__":
    unittest.main()
