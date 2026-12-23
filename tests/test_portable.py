"""Portable programs run as if they were installers: noticed, kept and listed."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import companions, core, installers  # noqa: E402


def write(path, text="MZ"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    return path


class PortableTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.pfx = os.path.join(t.name, "pfx")
        self.data = os.path.join(self.pfx, "drive_c/users/steamuser/AppData")
        self.community = os.path.join(self.data, "Roaming/Microsoft Flight Simulator 2024/Packages/Community")
        os.makedirs(self.community)
        self.exe = write(os.path.join(self.pfx, installers.STAGING_REL, "pop-out", "Pop Out.exe"))
        write(os.path.join(os.path.dirname(self.exe), "lib", "a.dll"))

    def snap(self):
        return installers.snapshot(self.pfx, self.community)

    def test_nothing_installed(self):
        before = self.snap()
        write(os.path.join(self.data, "Local/Temp/.net/Pop Out/x.exe"))     # unpacked while running
        write(os.path.join(self.data, "Roaming/Pop Out/settings.json"))     # its settings
        self.assertTrue(installers.is_portable(self.exe, before, self.snap()))

    def test_something_installed(self):
        for path in ("Local/Programs/hub/Hub.exe", "../../../Orbx/Central.exe", "../../../Program Files/A/a.exe"):
            before = self.snap()
            write(os.path.join(self.data, path))
            self.assertFalse(installers.is_portable(self.exe, before, self.snap()), path)

    def test_reinstalled_or_add_on(self):
        hub = write(os.path.join(self.data, "Local/Programs/hub/Hub.exe"))
        before = self.snap()
        write(hub, "MZ newer")
        self.assertFalse(installers.is_portable(self.exe, before, self.snap()))
        before = self.snap()
        write(os.path.join(self.community, "aircraft", "layout.json"), "{}")
        self.assertFalse(installers.is_portable(self.exe, before, self.snap()))

    def test_cancelled_installers_are_not_offered(self):
        for name in ("Setup.exe", "FSUIPC-Installer.exe", "thing.msi"):
            self.assertFalse(installers.is_portable("/x/" + name, set(), set()), name)

    def test_keep_and_list_switched_off(self):
        new = installers.keep(self.exe, self.pfx)
        installers.cleanup(self.pfx)
        self.assertEqual(new, os.path.join(self.data, "Local/Programs/Pop Out/Pop Out.exe"))
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(new), "lib", "a.dll")))
        companions.add("Pop Out", new, community=self.community, enabled=False)
        prog, = companions.read(self.community)
        self.assertTrue(prog.found and prog.disabled)

    def test_exe_inside_a_folder_of_the_zip(self):
        exe = write(os.path.join(self.pfx, installers.STAGING_REL, "tool", "v1", "Tool.exe"))
        self.assertTrue(installers.keep(exe, self.pfx).endswith("/Programs/Tool/v1/Tool.exe"))

    def test_newer_copy_keeps_settings(self):
        old = write(os.path.join(self.data, "Local/Programs/Pop Out/Pop Out.exe"), "old")
        ini = write(os.path.join(os.path.dirname(old), "my.ini"), "mine")
        installers.keep(self.exe, self.pfx)
        with open(old) as a, open(ini) as b:
            self.assertEqual((a.read(), b.read()), ("MZ", "mine"))

    def test_another_program_is_not_overwritten(self):
        other = write(os.path.join(self.data, "Local/Programs/Pop Out/other.exe"))
        with self.assertRaises(core.InstallError):
            installers.keep(self.exe, self.pfx)
        self.assertEqual(os.listdir(os.path.dirname(other)), ["other.exe"])
        self.assertTrue(os.path.isfile(self.exe))


if __name__ == "__main__":
    unittest.main()
