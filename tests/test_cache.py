"""Clearing the rolling cache: only the exact file, only with the sim closed. Temp folders."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import core, storage  # noqa: E402


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.prefix = os.path.join(self.tmp, "pfx")
        self.roaming = os.path.join(self.prefix, core.ROAMING_REL)
        self.c = os.path.join(self.roaming, "Packages", "Community")
        os.makedirs(self.c)
        self.cfg = os.path.join(self.roaming, "UserCfg.opt")
        self.path = os.path.join(self.roaming, storage.ROLLING_CACHE)
        for p in (self.cfg, self.path):
            with open(p, "wb") as fh:
                fh.write(b"x" * 8192)
        self.running = False
        for p in (mock.patch.object(core, "find_prefix", lambda: self.prefix),
                  mock.patch.object(core, "detect_community_path", lambda: self.c),
                  mock.patch.object(core, "sim_running", lambda: self.running)):
            p.start()
            self.addCleanup(p.stop)

    def test_found_and_cleared(self):
        path, size = storage.rolling_cache(self.c)
        self.assertEqual(path, self.path)
        self.assertGreater(size, 0)
        self.assertEqual(storage.clear_rolling_cache(path, self.c), size)
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(os.path.exists(self.cfg))
        self.assertIsNone(storage.rolling_cache(self.c))

    def test_sim_running_keeps_it(self):
        self.running = True
        with self.assertRaisesRegex(core.InstallError, "close MSFS"):
            storage.clear_rolling_cache(self.path, self.c)
        self.assertTrue(os.path.exists(self.path))

    def test_link_is_refused_and_its_target_kept(self):
        target = os.path.join(self.tmp, "elsewhere")
        os.rename(self.path, target)
        os.symlink(target, self.path)
        self.assertIsNone(storage.rolling_cache(self.c))
        with self.assertRaises(core.InstallError):
            storage.clear_rolling_cache(self.path, self.c)
        self.assertTrue(os.path.islink(self.path))
        self.assertTrue(os.path.exists(target))

    def test_folder_missing_or_no_config_is_not_identified(self):
        os.remove(self.cfg)
        self.assertIsNone(storage.rolling_cache(self.c))
        open(self.cfg, "w").close()
        os.remove(self.path)
        self.assertIsNone(storage.rolling_cache(self.c))
        os.mkdir(self.path)
        self.assertIsNone(storage.rolling_cache(self.c))

    def test_hand_chosen_folder_or_no_prefix(self):
        other = os.path.join(self.tmp, "other", "Community")
        os.makedirs(other)
        self.assertIsNone(storage.rolling_cache(other))
        with mock.patch.object(core, "find_prefix", lambda: None):
            self.assertIsNone(storage.rolling_cache(self.c))

    def test_only_the_path_asked_about(self):
        other = os.path.join(self.tmp, "keep")
        open(other, "w").close()
        with self.assertRaisesRegex(core.InstallError, "changed"):
            storage.clear_rolling_cache(other, self.c)
        self.assertTrue(os.path.exists(other))
        self.assertTrue(os.path.exists(self.path))

    def test_scan_reports_it(self):
        report = storage.scan([], self.c)
        self.assertEqual(report.cache[0], self.path)
        self.assertEqual([i.size for i in report.items if i.category == "rolling"], [report.cache[1]])


if __name__ == "__main__":
    unittest.main()
