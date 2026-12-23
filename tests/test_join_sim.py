"""Launch beside the running sim: the program joins the sim's own Windows session."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import companions  # noqa: E402


class JoinSimTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        c = os.path.join(self.d, "pfx/drive_c")
        self.community = os.path.join(c, "users/steamuser/AppData/Roaming/Microsoft Flight Simulator 2024/Packages/Community")
        os.makedirs(self.community)
        os.makedirs(os.path.join(c, "My App"))
        self.exe = os.path.join(c, "My App", "a b.exe")
        open(self.exe, "w").close()
        self.prog = companions.Program("A", "C:\\My App\\a b.exe", False, '--one "two three"')

    def test_only_joins_a_running_sim(self):
        cmd, _ = companions.launch_command(self.prog, self.community, ("protontricks", "/bin/pt"))
        self.assertEqual(cmd[:3], ["/bin/pt", "--appid", "2537590"])
        cmd, cwd = companions.launch_command(self.prog, self.community, sim="42")
        self.assertEqual(cmd[:2] + cmd[3:], ["bash", "-c", "mlm-join", "42", self.exe, "--one", "two three"])
        self.assertEqual(cwd, os.path.dirname(self.exe))

    def test_sandbox_lets_it_outlive_the_app(self):
        with mock.patch("msfsmodmanager.installers.sandboxed", return_value=True):
            cmd, _ = companions.launch_command(self.prog, self.community, sim="42")
        self.assertEqual(cmd[:2], ["flatpak-spawn", "--host"])
        self.assertNotIn("--watch-bus", cmd)

    @unittest.skipUnless(shutil.which("bash") and os.path.isdir("/proc/self"), "needs bash and /proc")
    def test_script(self):
        """A stand-in for the sim, whose program is <Proton>/files/lib/wine/…, and a fake nsenter."""
        files = os.path.join(self.d, "Proton 1", "files")
        os.makedirs(files + "/lib/wine/x86_64-unix")
        os.makedirs(files + "/bin")
        os.makedirs(self.d + "/bin")
        fake = files + "/lib/wine/x86_64-unix/wine-preloader"
        shutil.copy2(os.path.realpath(shutil.which("bash")), fake)
        for path, text in ((files + "/bin/wine", 'pwd; echo "$ODD|$WINESERVERSOCKET|$OUTSIDE"; printf "[%s]" "$@"; exit 7'),
                           (self.d + "/bin/nsenter", 'shift 5; exec "$@"')):
            with open(path, "w") as fh:
                fh.write("#!/bin/sh\n" + text + "\n")
            os.chmod(path, 0o755)
        sim = subprocess.Popen(["bash", "-c", "read _"], executable=fake, stdin=subprocess.PIPE,
                               env={"PATH": os.environ["PATH"], "ODD": "a b\n$(x)", "WINESERVERSOCKET": "9"})
        self.addCleanup(sim.communicate)        # closes its input, which ends it
        self.assertIsNone(sim.poll())
        cmd, cwd = companions.launch_command(self.prog, self.community, sim=str(sim.pid))
        env = dict(os.environ, PATH=self.d + "/bin:" + os.environ["PATH"], OUTSIDE="1")
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
        self.assertEqual(r.stdout, f"{cwd}\na b\n$(x)||\n[{self.exe}][--one][two three]", r.stderr)
        self.assertEqual(r.returncode, 7)
        os.remove(files + "/bin/wine")
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Switch it on in Side Programs", r.stderr)


if __name__ == "__main__":
    unittest.main()
