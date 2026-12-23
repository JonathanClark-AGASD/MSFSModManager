import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import _sandbox  # noqa: F401
from msfsmodmanager import installers, selfupdate


class SelfUpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_silent_outside_flatpak(self):
        marker = os.path.join(self.tmp, ".updated")
        open(marker, "w").close()
        with mock.patch.object(installers, "sandboxed", return_value=False):
            self.assertFalse(selfupdate.updated(marker))
        with mock.patch.object(installers, "sandboxed", return_value=True):
            self.assertTrue(selfupdate.updated(marker))
            self.assertFalse(selfupdate.updated(marker + "-no"))

    def test_branch_and_command(self):
        info = os.path.join(self.tmp, "info")
        with open(info, "w") as fh:
            fh.write("[Application]\nname=x\n[Instance]\nbranch=local\n")
        self.assertEqual(selfupdate.branch(info), "local")
        self.assertEqual(selfupdate.branch(info + "-no"), "")
        with mock.patch.object(installers, "sandboxed", return_value=True):
            cmd = selfupdate.restart_command("an.id", "local")
        self.assertNotIn("--watch-bus", cmd)
        self.assertEqual(cmd[-3:], ["flatpak", "run", "an.id//local"])

    @unittest.skipUnless(shutil.which("setsid"), "needs setsid")
    def test_restart_script_starts_the_program(self):
        out = os.path.join(self.tmp, "started")
        with mock.patch.object(installers, "sandboxed", return_value=False):
            cmd = selfupdate.restart_command("an.unused.name", "b", run=("sh", "-c", f'echo "$0" > {out}'))
        subprocess.run(cmd, check=True, timeout=15)
        for _ in range(200):
            if os.path.exists(out) and os.path.getsize(out):
                break
            time.sleep(0.1)
        with open(out) as fh:
            self.assertEqual(fh.read().strip(), "an.unused.name//b")


if __name__ == "__main__":
    unittest.main()
