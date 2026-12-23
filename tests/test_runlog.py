import os
import subprocess
import sys
import time
import unittest
from unittest import mock

import _sandbox  # noqa: F401
from msfsmodmanager import runlog


def py(code):
    return runlog.start([sys.executable, "-I", "-c", code])


class RunLogTest(unittest.TestCase):
    def test_exit_code_and_error_output(self):
        proc = py("import sys; print('hello'); print('broken', file=sys.stderr); sys.exit(3)")
        self.assertEqual(proc.wait(30), 3)
        out = proc.output()
        self.assertIn("hello", out)
        self.assertIn("broken", out)

    def test_only_the_end_is_kept_and_nothing_stalls(self):
        proc = py("import sys; sys.stdout.write('x' * 5_000_000); print('THE END')")
        self.assertEqual(proc.wait(60), 0)
        out = proc.output()
        self.assertLessEqual(len(out), runlog.LIMIT)
        self.assertIn("THE END", out)

    def test_program_outlives_its_reader(self):
        # a long-running program: its output is readable while it still runs
        proc = py("import time; print('ready', flush=True); time.sleep(30)")
        try:
            for _ in range(100):
                if "ready" in proc.output():
                    break
                time.sleep(0.05)
            self.assertIn("ready", proc.output())
            self.assertIsNone(proc.poll())
        finally:
            proc.kill()
            proc.wait()

    def test_clean_hides_the_home_folder_and_names(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/someone"}):
            got = runlog.clean("/home/someone/a Z:\\home\\someone\\b /home/someone-else SecretTag \x1b[31mred",
                               ["SecretTag"])
        self.assertEqual(got, "~/a Z:~\\b /home/someone-else … red")

    def test_clean_knows_both_home_spellings(self):
        with mock.patch.dict(os.environ, {"HOME": "/var/home/someone"}):
            self.assertEqual(runlog.clean("/home/someone/a /var/home/someone/b"), "~/a ~/b")

    def test_details(self):
        self.assertIn("Exit code 1", runlog.details(1, ""))
        self.assertIn("printed nothing", runlog.details(1, ""))


if __name__ == "__main__":
    unittest.main()
