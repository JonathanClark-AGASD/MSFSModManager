"""Launch in VR: the sim must never start before the headset is connected."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import core, installers, vr  # noqa: E402

CONFIG = r'''
"UserLocalConfigStore"
{
	"apps"
	{
		"1"
		{
			"LaunchOptions"		"PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES=1 %command%"
		}
		"2537590"
		{
			"cloud"
			{
				"last_sync_state"		"synchronized"
			}
			"LaunchOptions"		"OPTS"
		}
	}
}
'''


class StatusTests(unittest.TestCase):
    """The real script, with stand-ins for busctl and pgrep."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        os.makedirs(self.d + "/bin")
        os.makedirs(self.d + "/cfg/openxr/1")
        env = {"PATH": self.d + "/bin:" + os.environ["PATH"], "XDG_CONFIG_HOME": self.d + "/cfg"}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(installers, "sandboxed", lambda: False)):
            p.start()
            self.addCleanup(p.stop)
        self.tool("pgrep", "exit 1")
        self.tool("busctl", "exit 1")

    def tool(self, name, body):
        path = os.path.join(self.d, "bin", name)
        with open(path, "w") as fh:
            fh.write(f"#!/bin/sh\n{body}\n")
        os.chmod(path, 0o755)

    def test_states(self):
        self.assertEqual(vr.status(), "off")
        self.tool("busctl", "echo 'b false'")
        self.assertEqual(vr.status(), "waiting")
        self.tool("busctl", "echo 'b true'")
        self.assertEqual(vr.status(), "no-runtime")
        runtime = self.d + "/cfg/openxr/1/active_runtime.json"
        with open(runtime, "w") as fh:
            fh.write('{"runtime": {"library_path": "/x/steamvr.so"}}')
        self.assertEqual(vr.status(), "no-runtime")         # another VR system's
        with open(runtime, "w") as fh:
            fh.write('{"runtime": {"library_path": "/x/libopenxr_wivrn.so"}}')
        self.assertEqual(vr.status(), "ready")
        self.tool("pgrep", "exit 0")
        self.assertEqual(vr.status(), "steamvr")

    def test_looking_never_starts_wivrn(self):
        self.tool("busctl", f'echo "$@" > {self.d}/args; exit 1')
        vr.status()
        with open(self.d + "/args") as fh:
            self.assertIn("--auto-start=no", fh.read())

    def test_a_stuck_check_counts_as_off(self):
        with mock.patch.object(vr.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            self.assertEqual(vr.status(), "off")


class PreflightTests(unittest.TestCase):
    def run_states(self, states, proc=None):
        states = iter(states)
        opened = []
        with mock.patch.object(vr, "status", lambda: next(states)), \
             mock.patch.object(vr, "open_wivrn", lambda: opened.append(1) or proc):
            p = vr.Preflight()
            got = []
            try:
                while True:
                    got.append(p.tick())
            except StopIteration:
                return got, len(opened)

    def test_opens_wivrn_once_and_waits_for_a_steady_headset(self):
        proc = mock.Mock(**{"poll.return_value": None})
        got, opened = self.run_states(["off", "off", "waiting", "ready", "waiting", "ready", "ready"], proc)
        self.assertEqual(got, ["off", "off", "waiting", "waiting", "waiting", "waiting", "ready"])
        self.assertEqual(opened, 1)

    def test_running_wivrn_is_left_alone(self):
        self.assertEqual(self.run_states(["waiting", "steamvr", "no-runtime"]),
                         (["waiting", "steamvr", "no-runtime"], 0))

    def test_wivrn_that_fails(self):
        got, _ = self.run_states(["off", "off"], mock.Mock(**{"poll.return_value": 1}))
        self.assertEqual(got, ["off", "failed"])

    def test_not_installed(self):
        with mock.patch.object(vr, "status", lambda: "off"), mock.patch.object(vr, "wivrn_command", lambda: None):
            with self.assertRaises(core.InstallError):
                vr.Preflight().tick()

    def test_wivrn_outlives_the_app(self):
        with mock.patch.object(installers, "sandboxed", lambda: True), \
             mock.patch.object(vr, "wivrn_command", lambda: ["flatpak", "run", vr.WIVRN_ID]), \
             mock.patch.object(vr.runlog, "start") as start:
            vr.open_wivrn()
        cmd = start.call_args[0][0]
        self.assertEqual((cmd[:2], cmd[-1]), (["flatpak-spawn", "--host"], vr.WIVRN_ID))
        self.assertNotIn("--watch-bus", cmd)


class LaunchOptionTests(unittest.TestCase):
    def test_reads_only_the_sims_own_options(self):
        self.assertEqual(vr.launch_options(CONFIG.replace("OPTS", r"A=\"b c\" %command%")), 'A="b c" %command%')
        self.assertEqual(vr.launch_options("nonsense {"), "")

    def test_option_set(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "steam_roots", lambda: [d]):
            self.assertIsNone(vr.option_set())
            os.makedirs(d + "/userdata/7/config")
            for opts, want in (("X=1 %command%", False), (f"{vr.OPTION} X=1 %command%", True)):
                with open(d + "/userdata/7/config/localconfig.vdf", "w") as fh:
                    fh.write(CONFIG.replace("OPTS", opts))
                self.assertIs(vr.option_set(), want)


if __name__ == "__main__":
    unittest.main()
