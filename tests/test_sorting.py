"""Sort orders, install dates and the "New" tag, on temp folders."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import backup, core, names, sorting  # noqa: E402

DAY = 86400


def make(folder, name, title=None, mtime=None):
    pkg = os.path.join(folder, name)
    os.makedirs(pkg)
    with open(os.path.join(pkg, "manifest.json"), "w") as fh:
        json.dump({"title": title or name, "content_type": "MISC"}, fh)
    core.write_layout(pkg)
    if mtime:
        os.utime(pkg, (mtime, mtime))
    return pkg


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.machine("one")

    def machine(self, name):
        top = os.path.join(self.tmp, name)
        self.c = os.path.join(top, "Packages", "Community")
        os.makedirs(self.c)
        for p in (mock.patch.object(core, "CONFIG_HOME", os.path.join(top, "cfg")),
                  mock.patch.object(core, "SETTINGS_FILE", os.path.join(top, "cfg", "settings.json")),
                  mock.patch.object(core, "DATA_HOME", os.path.join(top, "data")),
                  mock.patch.object(core, "detect_community_path", lambda c=self.c: c),
                  mock.patch.object(core, "sim_running", lambda: False)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, core, "_community_cache", None)
        core.community_path(refresh=True)

    def scan(self):
        return core.scan_packages(self.c)


class OrderTests(unittest.TestCase):
    ITEMS = [("beta", 5, 300), ("Alpha", 1, 100), ("gamma", 9, 200), ("delta", 5, 300)]

    def order(self, mode):
        return [x[0] for x in sorting.ordered(self.ITEMS, mode, lambda x: x[0], lambda x: x[1], lambda x: x[2])]

    def test_orders(self):
        for mode in ("default", None, "junk"):
            self.assertEqual(self.order(mode), ["beta", "Alpha", "gamma", "delta"])
        self.assertEqual(self.order("name"), ["Alpha", "beta", "delta", "gamma"])
        self.assertEqual(self.order("size"), ["gamma", "beta", "delta", "Alpha"])
        self.assertEqual(self.order("date"), ["beta", "delta", "gamma", "Alpha"])

    def test_no_size_counts_as_none(self):
        self.assertEqual(sorting.ordered(["a", "b"], "size", str, {"a": None, "b": 2}.get, None), ["b", "a"])


class DateTests(Base):
    def test_existing_addons_are_not_new_and_keep_the_folder_date(self):
        old = int(time.time()) - 100 * DAY
        make(self.c, "old", mtime=old)
        make(self.c, "fresh")            # copied in by hand just now: still not "New"
        sorting.note(self.scan())
        self.assertEqual(sorting.new_names(), set())
        self.assertEqual(sorting.dates()["old"], old)

    def test_install_is_new_for_seven_days(self):
        src = os.path.join(self.tmp, "dl.zip")
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("mod/manifest.json", '{"title": "Mod"}')
            z.writestr("mod/layout.json", '{"content": []}')
        core.install(src, self.c, log=lambda *_: None)
        now = time.time()
        self.assertEqual(sorting.new_names(now), {"mod"})
        self.assertEqual(sorting.new_names(now + 7 * DAY - 60), {"mod"})
        self.assertEqual(sorting.new_names(now + 7 * DAY + 60), set())
        self.assertEqual(sorting.new_names(now - 30 * DAY), set())   # a date far ahead isn't trusted

    def test_off_on_rename_and_undone_removal_keep_the_date(self):
        old = int(time.time()) - 30 * DAY
        make(self.c, "mod", mtime=old)
        sorting.note(self.scan())
        p = self.scan()[0]
        names.rename(names.for_package(p), "Another name")
        core.set_enabled(self.scan()[0], False, self.c)
        core.set_enabled(self.scan()[0], True, self.c)
        removal = core.remove_package(self.scan()[0], self.c)
        sorting.note(self.scan())
        removal.undo()
        os.utime(os.path.join(self.c, "mod"))
        sorting.note(self.scan())
        self.assertEqual(sorting.dates()["mod"], old)
        self.assertEqual(sorting.new_names(), set())

    def test_carry_to_a_new_folder_name(self):
        sorting.record(["a"], when=1000)
        sorting.carry("/x/a", "/x/b")
        self.assertEqual(sorting.dates()["b"], 1000)

    def test_folders_lists_packages_on_and_off(self):
        make(self.c, "on")
        make(core.disabled_path(self.c), "off")
        os.makedirs(os.path.join(self.c, "stray"))
        self.assertEqual(sorting.folders(self.c), {"on", "off"})


class BackupDateTests(Base):
    def test_dates_and_sort_go_into_a_backup(self):
        make(self.c, "mod")
        sorting.record(["mod", "gone"], when=5000)
        sorting.note(self.scan())
        core.save_settings(sort={"addons": "size", "all": "date"})
        out = os.path.join(self.tmp, "b.msfsbackup")
        backup.create(out, community=self.c)
        self.machine("two")
        sorting.record(["mod"], when=9000)        # installed here later: the later date stays
        sorting.record(["here-only"], when=7000)
        b = backup.open_backup(out, self.c)
        with b:
            self.assertIn("settings", b.parts)
            backup.restore(b, ["settings"], self.c)
        s = core.load_settings()
        self.assertEqual(s["sort"], {"addons": "size", "all": "date"})
        self.assertEqual(s["installed"], {"mod": 9000, "gone": 5000, "here-only": 7000})

    def test_bad_values_in_a_backup_are_dropped(self):
        got = backup._clean_settings({"installed": {"ok": 5, "../x": 5, "b": "soon", "c": True},
                                      "sort": {"all": "size", "addons": "rm", "storage": "name"}})
        self.assertEqual(got, {"installed": {"ok": 5}, "sort": {"all": "size"}})


if __name__ == "__main__":
    unittest.main()
