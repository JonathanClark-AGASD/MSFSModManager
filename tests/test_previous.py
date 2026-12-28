"""Keeping the version an update replaces, and going back to it (scratch folders only)."""
import _sandbox  # noqa: F401
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import core, history, previous  # noqa: E402


def quiet(_m):
    pass


class Previous(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        self.trashed = []
        for p in (mock.patch.object(core, "trash", self._trash), mock.patch.object(core, "sim_running", lambda: False),
                  mock.patch.object(core, "DATA_HOME", os.path.join(self.d, "data")),
                  mock.patch.object(core, "SETTINGS_FILE", os.path.join(self.d, "settings.json"))):
            p.start()
            self.addCleanup(p.stop)

    def _trash(self, path):
        self.trashed.append((os.path.basename(path), core.package_version(path)))
        shutil.rmtree(path)

    def install(self, version, text=None, replace="keep", name="mod"):
        src = os.path.join(self.d, f"dl-{version}", name)
        shutil.rmtree(src, ignore_errors=True)
        os.makedirs(src)
        for f, s in (("manifest.json", json.dumps({"title": name.title(), "package_version": version})),
                     ("a.txt", text or "version " + version), ("layout.json", '{"content": []}')):
            with open(os.path.join(src, f), "w") as fh:
                fh.write(s)
        return core.install(src, community=self.community, replace=replace, log=quiet)[0]

    def version(self, folder="Community", name="mod"):
        return core.package_version(os.path.join(self.d, "Packages", folder, name))

    def kept(self):
        return {n: c.version for n, c in previous.copies(self.community).items()}

    def test_without_the_tick_nothing_is_kept(self):
        self.install("1.0")
        self.install("2.0", replace=True)
        self.assertEqual((self.version(), self.kept(), self.trashed), ("2.0", {}, [("mod", "1.0")]))
        self.assertFalse(os.path.exists(os.path.join(self.d, "Packages", previous.FOLDER)))

    def test_keep_go_back_and_forth(self):
        self.install("1.0")
        self.install("2.0")
        self.assertEqual((self.version(), self.kept(), self.trashed), ("2.0", {"mod": "1.0"}, []))
        previous.go_back("mod", self.community)
        self.assertEqual((self.version(), self.kept()), ("1.0", {"mod": "2.0"}))
        previous.go_back("mod", self.community)
        self.assertEqual((self.version(), self.kept()), ("2.0", {"mod": "1.0"}))
        self.assertEqual(os.listdir(self.community), ["mod"])

    def test_only_one_is_kept(self):
        for v in ("1.0", "2.0", "3.0"):
            self.install(v)
        self.assertEqual((self.version(), self.kept(), self.trashed), ("3.0", {"mod": "2.0"}, [("mod", "1.0")]))

    def test_the_same_again_keeps_the_older_one(self):
        for v in ("1.0", "2.0", "2.0"):
            self.install(v)
        self.assertEqual((self.version(), self.kept(), self.trashed), ("2.0", {"mod": "1.0"}, [("mod", "2.0")]))

    def test_same_number_but_changed_is_kept(self):
        self.install("1.0", "one")
        self.install("1.0", "another")
        self.assertEqual(self.kept(), {"mod": "1.0"})

    def test_it_stays_off_and_in_community2024(self):
        c24, off = core.community2024_path(self.community), "Community2024-disabled"
        self.install("1.0")
        os.makedirs(os.path.join(self.d, "Packages", off))
        os.rename(os.path.join(self.community, "mod"), os.path.join(self.d, "Packages", off, "mod"))
        self.install("2.0")
        self.assertTrue(previous.copies(self.community)["mod"].only2024)
        previous.go_back("mod", self.community)
        self.assertEqual((self.version(off), self.kept()), ("1.0", {"mod": "2.0"}))
        shutil.rmtree(os.path.join(self.d, "Packages", off, "mod"))     # removed: comes back switched on
        previous.go_back("mod", self.community)
        self.assertEqual((core.package_version(os.path.join(c24, "mod")), self.kept()), ("2.0", {}))

    def test_moved_between_folders_still_one_copy(self):
        self.install("1.0")
        self.install("2.0")
        c24 = core.community2024_path(self.community)
        os.makedirs(c24)
        os.rename(os.path.join(self.community, "mod"), os.path.join(c24, "mod"))
        previous.go_back("mod", self.community)
        self.assertEqual((self.version("Community2024"), self.kept()), ("1.0", {"mod": "2.0"}))
        self.install("3.0")
        self.assertEqual((self.version("Community2024"), self.kept()), ("3.0", {"mod": "1.0"}))

    def failing(self, *bad):
        real, calls = os.rename, []

        def rename(a, b):
            calls.append(a)
            if len(calls) in bad:
                raise OSError(5, "Input/output error")
            real(a, b)
        return mock.patch.object(os, "rename", rename)

    def test_a_failed_swap_changes_nothing(self):
        self.install("1.0")
        self.install("2.0")
        for n in (1, 2, 3):
            with self.failing(n), self.assertRaises(OSError):
                previous.go_back("mod", self.community)
            self.assertEqual((self.version(), self.kept(), os.listdir(self.community)), ("2.0", {"mod": "1.0"}, ["mod"]))

    def test_a_failed_install_puts_it_back(self):
        self.install("1.0")
        staged = os.path.join(self.community, ".mlm-staging-mod")
        shutil.copytree(os.path.join(self.community, "mod"), staged)
        with open(os.path.join(staged, "a.txt"), "w") as fh:
            fh.write("something longer")
        for n, error in ((1, core.InstallError), (2, OSError)):
            with self.failing(n), self.assertRaises(error):
                core._place(staged, self.community, "mod", "keep", quiet)
            self.assertEqual((self.version(), self.kept(), self.trashed), ("1.0", {}, []))

    def test_not_while_the_sim_runs(self):
        self.install("1.0")
        self.install("2.0")
        with mock.patch.object(core, "sim_running", lambda: True), self.assertRaises(core.InstallError):
            previous.go_back("mod", self.community)
        self.assertEqual(self.version(), "2.0")

    def test_links_are_replaced_as_before(self):
        self.install("1.0", name="elsewhere")
        os.makedirs(os.path.join(self.d, "dev"))
        os.rename(os.path.join(self.community, "elsewhere"), os.path.join(self.d, "dev", "mod"))
        os.symlink(os.path.join(self.d, "dev", "mod"), os.path.join(self.community, "mod"))
        with mock.patch.object(core, "trash", os.unlink):
            self.install("2.0")
        self.assertEqual((self.version(), self.kept()), ("2.0", {}))
        self.assertTrue(os.path.isdir(os.path.join(self.d, "dev", "mod")))

    def test_remove_and_undo(self):
        self.install("1.0")
        self.install("2.0")
        r = previous.remove(list(previous.copies(self.community).values()), self.community)
        self.assertEqual(self.kept(), {})
        r.undo()
        self.assertEqual(self.kept(), {"mod": "1.0"})
        previous.remove(list(previous.copies(self.community).values()), self.community).finish(permanent=True)
        self.assertEqual((self.version(), self.kept()), ("2.0", {}))

    def test_the_question_knows_what_it_replaces(self):
        self.install("1.0")
        with self.assertRaises(core.AlreadyInstalled) as cm:
            self.install("2.0", replace=False)
        self.assertEqual(cm.exception.replaces, "mod")

    def test_other_files_under_the_same_number(self):
        self.install("1.0", "one")
        with self.assertRaises(core.AlreadyInstalled) as cm:
            self.install("1.0", "two", replace=False)          # as long as the first
        self.assertEqual(cm.exception.change, "changed")
        with self.assertRaises(core.AlreadyInstalled) as cm:
            self.install("1.0", "one", replace=False)
        self.assertEqual(cm.exception.change, "same")

    def test_swaps_under_the_same_number_are_history(self):
        clock = [1_700_000_000]

        def look(later):
            clock[0] += later
            history.look(core.scan_packages(self.community), {}, self.community, clock[0])
            return [e["what"] for e in history.entries()]
        self.install("1.0", "one")
        look(0)
        self.install("1.0", "two")
        self.assertEqual(look(999), ["files"])
        previous.go_back("mod", self.community)
        self.assertEqual(look(999), ["files", "back"])
        previous.go_back("mod", self.community)
        self.assertEqual(look(5), ["files"])                   # and straight back again
        self.assertEqual(look(999), ["files"])

    def test_the_date_of_the_files(self):
        def date(*when):
            with open(os.path.join(self.d, "layout.json"), "w") as fh:
                json.dump({"content": [{"path": "a", "size": 1, "date": w} for w in when]}, fh)
            return previous.files_date(self.d)
        real = (1_700_000_000 + 11644473600) * 10_000_000
        self.assertEqual(date(5, real), "2023-11-14")
        self.assertEqual([date(), date(0), date("x", None, True), date(1 << 70)], [""] * 4)

    def test_off_unless_asked(self):
        self.assertFalse(previous.on_by_default())
        core.save_settings(keep_previous=True)
        self.assertTrue(previous.on_by_default())


if __name__ == "__main__":
    unittest.main()
