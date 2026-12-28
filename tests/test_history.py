"""What changed among the add-ons, and when (scratch folders only)."""
import _sandbox  # noqa: F401
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from msfsmodmanager import backup, core, history, simupdate  # noqa: E402

T = 1_700_000_000


class History(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.community = os.path.join(self.d, "Packages", "Community")
        os.makedirs(self.community)
        for p in (mock.patch.object(core, "DATA_HOME", os.path.join(self.d, "data")),
                  mock.patch.object(core, "CONFIG_HOME", os.path.join(self.d, "config")),
                  mock.patch.object(core, "SETTINGS_FILE", os.path.join(self.d, "config", "settings.json")),
                  mock.patch.object(history, "_looked", True), mock.patch.object(history, "_why", ("", ()))):
            p.start()
            self.addCleanup(p.stop)
        self.now, self.stamps = T, {}

    def put(self, name, version="1.0", folder="Community"):
        d = os.path.join(self.d, "Packages", folder, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "manifest.json"), "w") as fh:
            json.dump({"title": name.title(), "package_version": version}, fh)

    def move(self, name, a, b):
        os.makedirs(os.path.join(self.d, "Packages", b), exist_ok=True)
        os.rename(os.path.join(self.d, "Packages", a, name), os.path.join(self.d, "Packages", b, name))

    def look(self, later=3600):
        self.now += later
        history.look(core.scan_packages(self.community), self.stamps, self.community, self.now)
        return [f"{e['name']}: {history.describe(e)}" for e in history.entries()]

    def test_the_first_look_starts_with_known_dates(self):
        self.put("a")
        self.put("b")
        self.stamps = {"a": T - 86400}
        self.assertEqual(self.look(), ["a: Installed v1.0"])
        self.assertEqual(history.entries()[0]["t"], T - 86400)
        self.assertEqual(self.look(), ["a: Installed v1.0"])

    def test_everything_that_can_change(self):
        self.put("a")
        self.look()
        self.put("b", "2.0")
        self.look()
        self.put("a", "1.10")
        self.look()
        self.put("a", "1.9")
        self.look()
        self.move("a", "Community", "Community-disabled")
        self.look()
        self.move("a", "Community-disabled", "Community2024")
        self.look()
        shutil.rmtree(os.path.join(self.community, "b"))
        self.assertEqual(self.look(), [
            "b: Installed v2.0", "a: Updated: v1.0 → v1.10", "a: Went back: v1.10 → v1.9", "a: Switched off",
            "a: Switched on", "a: Moved to Community2024 (MSFS 2024 only)", "b: Removed v2.0"])

    def test_installed_again_but_not_from_a_restored_date(self):
        self.put("a")
        self.look()
        self.stamps = {"a": T - 500}        # a backup knew when it was installed
        self.assertEqual(self.look(), [])
        self.stamps = {"a": self.now + 60}
        self.assertEqual(self.look(), ["a: Installed again v1.0"])

    def test_undone_at_once_is_not_history(self):
        self.put("a")
        self.look()
        keep = os.path.join(self.d, "held")
        os.rename(os.path.join(self.community, "a"), keep)
        self.assertEqual(self.look(), ["a: Removed v1.0"])
        os.rename(keep, os.path.join(self.community, "a"))
        self.assertEqual(self.look(later=8), [])
        self.move("a", "Community", "Community-disabled")
        self.look()
        self.move("a", "Community-disabled", "Community")
        self.assertEqual(self.look(), ["a: Switched off", "a: Switched on"])        # an hour later: that counts

    def test_found_at_the_start_and_why(self):
        self.put("a")
        self.look()
        before = self.now
        self.move("a", "Community", "Community-disabled")
        with mock.patch.object(history, "_looked", False):
            self.look()
        self.assertEqual(history.entries()[-1]["since"], before)
        self.move("a", "Community-disabled", "Community")
        self.put("b")
        history.because("Profile X", "on")
        self.look()
        got = {e["what"]: e.get("why") for e in history.entries()[-2:]}
        self.assertEqual(got, {"on": "Profile X", "added": None})
        self.put("c")
        self.look()
        self.assertNotIn("why", history.entries()[-1])

    def test_a_profile_is_one_group(self):
        for n in "abc":
            self.put(n)
        core.save_settings(profiles={"Short": {"enabled": ["a"], "disabled": ["b", "c"]}})
        self.look()
        core.apply_profile("Short", self.community)
        self.look()
        (group,) = history.groups(history.entries())
        self.assertEqual((history.heading(group), group[0]["why"]), ("2 add-ons switched off", "Profile “Short”"))
        self.assertEqual(len(history.matching(history.entries(), "short B")), 1)

    def test_another_sim_folder_is_not_a_change(self):
        self.put("a")
        self.look()
        other = os.path.join(self.d, "Other", "Community")
        os.makedirs(other)
        history.look([], {}, other, self.now + 5)
        self.assertEqual(history.entries(), [])

    def test_sim_updates(self):
        exe = os.path.join(self.d, "sim.exe")
        with open(exe, "w") as fh:
            fh.write("x")
        os.utime(exe, (T, T))
        for v in ("1.0", "1.1", "1.1"):
            with mock.patch.object(simupdate, "_install", lambda: (exe, "")), \
                    mock.patch.object(simupdate, "_known", {}), mock.patch.object(simupdate, "exe_version", lambda _p, v=v: v):
                simupdate.status()
        (e,) = history.entries()
        self.assertEqual((history.describe(e), e["t"]), ("The sim was updated: 1.0 → 1.1", T))

    def test_damaged_files_do_no_harm(self):
        os.makedirs(core.DATA_HOME)
        for text in ("", "[]", '{"entries": 5, "now": [], "at": "x"}', '{"entries": [{"what": "on"}, 7, null], "now": {"a": 3}, "at": 5}'):
            with open(history._file(), "w") as fh:
                fh.write(text)
            self.put("a")
            self.look()
            history.groups(history.entries())

    def test_it_never_grows_without_end(self):
        got = history.clean([{"t": i + 1, "what": "on", "name": "a", "title": "A", "old": "on", "new": "off"} for i in range(5000)])
        self.assertEqual((len(got), got[-1]["t"]), (history.MAX, 5000))

    def test_backup_and_restore(self):
        self.put("a")
        self.stamps = {"a": T}
        self.look()
        file = os.path.join(self.d, "b.zip")
        backup.create(file, community=self.community)
        os.remove(history._file())
        history.sim_updated("1", "2", T + 5)
        with backup.open_backup(file, self.community) as b:
            self.assertNotIn("history", b.settings)
            self.assertIn("settings", b.parts)
            backup.restore(b, ["settings"], community=self.community)
        self.assertEqual([e["what"] for e in history.entries()], ["added", "sim"])


if __name__ == "__main__":
    unittest.main()
