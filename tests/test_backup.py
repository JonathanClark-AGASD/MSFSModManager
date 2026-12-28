"""Backup and restore: a synthetic sim and app data folder, no PyGObject needed."""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sandbox  # noqa: E402,F401
from msfsmodmanager import backup, companions, controllers, controls, core, names  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n"
LIV = "SimObjects/Airplanes/Jet/liveries/me/red"
THUMB = LIV + "/thumbnail/thumbnail.png"
ADDED = LIV + "/thumbnail/thumbnail_side.png"
KEY = "red-pack/" + core.slug(LIV)
EXE = ('<?xml version="1.0" encoding="Windows-1252"?>\r\n<SimBase.Document Type="Launch" version="1,0">'
       '<Launch.Addon><Name>Helper</Name><Disabled>False</Disabled><Path>C:\\Tools\\helper.exe</Path>'
       '<CommandLine>--quiet</CommandLine></Launch.Addon></SimBase.Document>\r\n')
INI = "[SYSTEM]\r\n; note\r\nSyncBaro={}\r\n[SOUND]\r\nVolCockpit={}\r\n"


def write(path, data="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def tree(top):
    return {os.path.relpath(os.path.join(d, f), top): read(os.path.join(d, f))
            for d, _, files in os.walk(top) for f in files}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.running = False
        self.machine("one")
        self.file = os.path.join(self.tmp, "out", "b.msfsbackup")
        os.makedirs(os.path.dirname(self.file))

    def machine(self, name):
        """Switch to a (new) computer: its own app data and sim."""
        self.top = os.path.join(self.tmp, name)
        roaming = os.path.join(self.top, "pfx", core.ROAMING_REL)
        self.c = os.path.join(roaming, "Packages", "Community")
        self.data, self.cfg = os.path.join(self.top, "data"), os.path.join(self.top, "cfg")
        for d in (self.c, self.data, self.cfg):
            os.makedirs(d, exist_ok=True)
        self.exe = os.path.join(roaming, "exe.xml")
        for p in getattr(self, "patches", []):
            p.stop()
        self.patches = [mock.patch.object(core, "DATA_HOME", self.data), mock.patch.object(core, "CONFIG_HOME", self.cfg),
                        mock.patch.object(core, "SETTINGS_FILE", os.path.join(self.cfg, "settings.json")),
                        mock.patch.object(core, "detect_community_path", lambda c=self.c: c),
                        mock.patch.object(core, "sim_running", lambda: self.running)]
        for p in self.patches:
            p.start()
        core.community_path(refresh=True)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        core._community_cache = None

    def livery(self, title="Red Pack", name="Red", thumb=PNG + b"author"):
        root = os.path.join(self.c, "red-pack")
        shutil.rmtree(root, ignore_errors=True)
        write(os.path.join(root, "manifest.json"), json.dumps({"title": title, "package_version": "1.0"}))
        write(os.path.join(root, LIV, "livery.cfg"), f'[GENERAL]\nname = "{name}"\n')
        write(os.path.join(root, THUMB), thumb)
        core.write_layout(root)
        return root

    def maddog(self, sync=0, vol=50, extra=""):
        root = os.path.join(self.c, core.MADDOG_PKG)
        write(os.path.join(root, "manifest.json"), '{"title": "Maddog X"}')
        write(os.path.join(root, "Data/maddogx.ini"), INI.format(sync, vol) + extra)
        core.write_layout(root)
        return os.path.join(root, "Data/maddogx.ini")

    def subject(self, root, rel=LIV + "/livery.cfg"):
        s = names.Subject(root, "red-pack", rel, *backup.NAME_FILES[os.path.basename(rel)], None, "x")
        s.current = names._get(s)
        return s

    def picture(self, root, data=PNG + b"mine"):
        """What pictures.apply() leaves behind, without needing GdkPixbuf."""
        orig = os.path.join(self.data, "pictures", KEY, "original")
        write(os.path.join(orig, "files", THUMB), read(os.path.join(root, THUMB)))
        write(os.path.join(orig, ".existed"), THUMB)
        write(os.path.join(orig, ".targets"), THUMB + "\n" + ADDED)
        write(os.path.join(self.data, "pictures", KEY, "mine", "aa.png"), data)
        write(os.path.join(root, THUMB), data)
        write(os.path.join(root, ADDED), data)
        core.update_layout_files(root, [THUMB, ADDED])

    def converted(self, package="me-jet-livery-blue", installed=True):
        home = os.path.join(self.data, "converted", package)
        write(os.path.join(home, "record.json"), json.dumps(
            {"package": package, "original": "blue-2020", "aircraft": "Jet", "converted": "2026-01-01 10:00",
             "moved_from_community": True}))
        write(os.path.join(home, "original/blue-2020/manifest.json"), '{"title": "Blue 2020"}')
        write(os.path.join(home, "original/blue-2020/tex/a.dds"), b"D" * 5000)
        if installed:
            write(os.path.join(self.c, package, "manifest.json"), '{"title": "Blue"}')

    def fill(self):
        """Everything a backup can hold."""
        self.tool = os.path.join(self.tmp, "tool.AppImage")
        write(self.tool)
        os.chmod(self.tool, 0o755)
        core.save_settings(picture_size="large", profiles={"Fly": {"enabled": ["red-pack"], "disabled": ["gone"]}},
                           linux_programs=[{"name": "Tool", "path": self.tool, "with_msfs": True}])
        write(self.exe, EXE)
        write(os.path.join(self.top, "pfx/drive_c/Tools/helper.exe"))
        write(os.path.join(self.data, "backups/exe.xml.original"), "<first/>")
        self.maddog(1, 80)
        root = self.livery()
        names.rename(self.subject(root), "My Red")
        names.rename(self.subject(root, "manifest.json"), "My Pack")
        self.picture(root)
        self.converted()
        return root

    def save(self, **kw):
        return backup.create(self.file, community=self.c, **kw)

    def restore(self, parts=tuple(backup.PARTS)):
        with backup.open_backup(self.file, self.c) as b:
            return backup.restore(b, parts, self.c)

    def restore_picture_original(self, root):
        """What pictures.restore() does with the kept originals."""
        orig = os.path.join(self.data, "pictures", KEY, "original")
        existed = core.read_text(os.path.join(orig, ".existed")).splitlines()
        for rel in core.read_text(os.path.join(orig, ".targets")).splitlines():
            if rel in existed:
                shutil.copy2(os.path.join(orig, "files", rel), os.path.join(root, rel))
            else:
                os.remove(os.path.join(root, rel))

    def layout_ok(self, root):
        self.assertEqual(core.layout_problems(root), type(core.layout_problems(root))())


class ControlsTest(Base):
    def test_throttle_stops_only_go_to_the_saved_ones(self):
        from test_throttles import ini, t
        work = os.path.join(self.tmp, "roaming", "WASM", "MSFS2020", "flybywire-aircraft-a320-neo", "work")
        os.makedirs(work)
        path = os.path.join(work, t.FILE)
        with open(path, "w") as fh:
            fh.write(ini())
        with mock.patch.dict(os.environ, MLM_ROAMING=os.path.join(self.tmp, "roaming")):
            self.save()
            values = t.setups()[0].values
            self.machine("two")
            t.keep("flybywire-aircraft-a320-neo", "Echo", values)
            stamp = os.stat(path).st_mtime_ns
            out = self.restore(("controls",))
            self.assertIn("1 saved throttle calibration", out.done)
            got = t.saved()
            self.assertEqual((len(got), got[1]["name"], got[0]["values"]), (2, "Echo", values))
            self.assertEqual(os.stat(path).st_mtime_ns, stamp)

    NOTE = {"file": "f1", "name": "Mine", "device": "Yoke", "kind": "Airplanes", "note": "brakes", "aircraft": []}

    def check(self, when):
        return {"controller": "Yoke", "test": "Hands Off", "when": when,
                "findings": [{"level": "ok", "title": "Axis X", "text": "Steady."}]}

    def test_added_to_what_is_here_and_undone(self):
        core.save_settings(picture_size="large")
        controls.save_notes([self.NOTE])
        controllers.save_result(self.check("2026-01-01 10:00"))
        controllers.name_axis("Yoke", 4, "Mini-stick")
        self.save()
        self.machine("two")
        other = dict(self.NOTE, file="f2", note="mine")
        controls.save_notes([dict(self.NOTE, note="older"), other])
        controllers.save_result(self.check("2026-02-02 10:00"))
        controllers.name_axis("Yoke", 4, "Older")
        controllers.name_axis("Yoke", 2, "Lever")
        before = tree(self.data)
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual((b.manifest["format"], b.counts["controls"]), (2, 3))
        out = self.restore(("controls",))
        self.assertEqual(out.done, ["1 control layout note", "1 controller check-up", "1 control name"])
        self.assertEqual(controllers.axis_names("Yoke"), {2: "Lever", 4: "Mini-stick"})
        self.assertEqual(controls.load_notes(), [other, self.NOTE])
        self.assertEqual([r["when"] for r in controllers.results()], ["2026-02-02 10:00", "2026-01-01 10:00"])
        self.restore(("controls",))                                     # twice adds nothing
        self.assertEqual(len(controllers.results()), 2)
        backup.undo_last(self.c)
        backup_free = {k: v for k, v in tree(self.data).items() if k in before}
        self.assertEqual(set(backup_free), set(before))

    def test_older_versions_can_still_read_one_without_notes(self):
        core.save_settings(picture_size="large")
        self.save()
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual(b.manifest["format"], 1)


class RoundTripTest(Base):
    def test_new_computer(self):
        self.fill()
        saved = self.save()
        self.assertEqual(saved.skipped, [])
        self.assertEqual(os.listdir(os.path.dirname(self.file)), ["b.msfsbackup"])
        old_data = {k: v for k, v in tree(self.data).items() if not k.startswith("names")}
        self.machine("two")
        root = self.livery()
        ini = self.maddog(0, 10)
        write(os.path.join(self.c, "me-jet-livery-blue/manifest.json"), '{"title": "Blue"}')
        out = self.restore()
        self.assertEqual(out.missing, [])
        self.assertEqual(core.load_settings()["linux_programs"][0]["with_msfs"], True)
        self.assertEqual(core.profiles()["Fly"]["disabled"], ["gone"])
        self.assertEqual(read(self.exe), EXE.encode())
        self.assertTrue(any("Helper" in n for n in out.notes))          # helper.exe isn't here
        self.assertEqual(read(ini), INI.format(1, 80).encode())
        self.assertEqual(core.read_json(os.path.join(root, "manifest.json"))["title"], "My Pack")
        self.assertIn(b'"My Red"', read(os.path.join(root, LIV, "livery.cfg")))
        self.assertEqual(read(os.path.join(root, ADDED)), PNG + b"mine")
        self.layout_ok(root)
        new = tree(self.data)
        for k, v in old_data.items():
            if not k.endswith("record.json") and not k.startswith("backups/maddog"):
                self.assertEqual(new.get(k), v, k)
        self.assertEqual(names.restore(self.subject(root)), "Red")
        self.assertEqual(names.restore(self.subject(root, "manifest.json")), "Red Pack")
        self.restore_picture_original(root)
        self.assertEqual(read(os.path.join(root, THUMB)), PNG + b"author")
        self.assertFalse(os.path.exists(os.path.join(root, ADDED)))

    def test_undo_puts_everything_back(self):
        self.fill()
        self.save()
        self.machine("two")
        self.livery()
        self.maddog(0, 10)
        write(self.exe, EXE.replace("Helper", "Other"))
        core.save_settings(picture_size="small")
        before = tree(self.top)
        self.restore()
        self.assertNotEqual(tree(self.top), before)
        self.assertFalse(backup.last_restore()[2])
        self.assertEqual(backup.undo_last(self.c), [])
        self.assertEqual(tree(self.top), before)
        self.assertFalse(os.path.exists(os.path.join(self.data, "pictures")))
        self.assertIsNone(backup.last_restore())

    def test_partial(self):
        self.fill()
        self.save()
        self.machine("two")
        root = self.livery()
        before = tree(self.c)
        self.restore(["linux"])
        self.assertEqual(list(core.load_settings()), ["linux_programs"])
        self.assertEqual(tree(self.c), before)
        self.assertFalse(os.path.exists(self.exe))
        self.restore(["names"])
        self.assertIn(b"My Red", read(os.path.join(root, LIV, "livery.cfg")))
        self.assertEqual(read(os.path.join(root, THUMB)), PNG + b"author")

    def test_without_originals(self):
        self.fill()
        small, conv, n = backup.sizes(self.c)
        self.assertEqual(n, 1)
        self.assertGreater(conv, 5000)
        self.save(include_converted=False)
        with backup.open_backup(self.file, self.c) as b:
            self.assertNotIn("converted", b.parts)
            self.assertFalse(b.manifest["converted_included"])

    def test_empty_app(self):
        self.save()
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual(b.parts, [])

    def test_cancel_and_failure_leave_nothing(self):
        self.fill()
        write(self.file, "older backup")
        with self.assertRaises(backup.Cancelled):
            self.save(cancelled=lambda: True)
        with mock.patch.object(backup, "open_backup", side_effect=OSError("disk")), self.assertRaises(OSError):
            self.save()
        self.assertEqual(os.listdir(os.path.dirname(self.file)), ["b.msfsbackup"])
        self.assertEqual(read(self.file), b"older backup")

    def test_no_space(self):
        self.fill()
        self.save()
        full = mock.patch.object(shutil, "disk_usage", return_value=mock.Mock(free=1000))
        with full, self.assertRaisesRegex(backup.BackupError, "free space"):
            self.save()
        with full, self.assertRaisesRegex(backup.BackupError, "free space"):
            self.restore()
        self.assertIsNone(backup.last_restore())

    def test_links_and_programs_stay_out(self):
        self.converted()
        top = os.path.join(self.data, "converted/me-jet-livery-blue/original/blue-2020")
        os.symlink("/etc/passwd", os.path.join(top, "link.txt"))
        os.symlink("/etc", os.path.join(top, "folder"))
        write(os.path.join(top, "tool.exe"))
        self.assertEqual(len(self.save().skipped), 3)
        self.assertFalse(any("link" in n or "folder" in n or "exe" in n for n in zipfile.ZipFile(self.file).namelist()))

    def test_only_while_sim_is_closed(self):
        self.fill()
        self.save()
        self.running = True
        with self.assertRaisesRegex(backup.BackupError, "close MSFS"):
            self.restore()
        self.running = False
        self.restore()
        self.running = True
        with self.assertRaisesRegex(backup.BackupError, "close MSFS"):
            backup.undo_last(self.c)


class PackageTest(Base):
    def test_app_data_lost_but_addons_intact(self):
        """A reinstalled app: the add-ons still have the new names and pictures."""
        root = self.fill()
        self.save()
        shutil.rmtree(self.data)
        os.makedirs(self.data)
        before = tree(root)
        self.restore()
        self.assertEqual({k: v for k, v in tree(root).items() if k != "layout.json"},
                         {k: v for k, v in before.items() if k != "layout.json"})
        self.assertEqual(names.restore(self.subject(root)), "Red")
        self.restore_picture_original(root)
        self.assertEqual(read(os.path.join(root, THUMB)), PNG + b"author")
        self.assertFalse(os.path.exists(os.path.join(root, ADDED)))

    def test_addon_updated_since(self):
        """The originals to go back to are the update's, not the ones from the backup."""
        self.fill()
        self.save()
        self.machine("two")
        root = self.livery("Red Pack 2", "Red v2", PNG + b"author v2")
        self.restore()
        self.assertEqual(names.restore(self.subject(root)), "Red v2")
        self.assertEqual(names.restore(self.subject(root, "manifest.json")), "Red Pack 2")
        self.restore_picture_original(root)
        self.assertEqual(read(os.path.join(root, THUMB)), PNG + b"author v2")

    def test_changed_again_here(self):
        """Renamed and given another picture on this computer: its true originals survive."""
        self.fill()
        self.save()
        self.machine("two")
        root = self.livery()
        names.rename(self.subject(root), "Something Else")
        self.picture(root, PNG + b"other")
        self.restore()
        self.assertEqual(read(os.path.join(root, THUMB)), PNG + b"mine")
        self.assertEqual(names.restore(self.subject(root)), "Red")
        self.restore_picture_original(root)
        self.assertEqual(read(os.path.join(root, THUMB)), PNG + b"author")

    def test_stale_rename_and_picture_not_saved(self):
        self.fill()
        self.livery()       # an update brought the author's name and picture back
        self.save()
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual(b.names, [])
            self.assertEqual(b.manifest["pictures"], {})

    def test_missing_addons(self):
        self.fill()
        self.save()
        self.machine("two")
        out = self.restore()
        self.assertEqual({a["name"] for a in out.missing}, {"red-pack", core.MADDOG_PKG, "me-jet-livery-blue"})
        self.assertEqual(os.listdir(self.c), [])
        notes = "\n".join(out.notes)
        self.assertIn("My Red", notes)
        self.assertIn("red-pack", notes)
        self.assertIn("Maddog", notes)
        self.assertFalse(os.path.exists(os.path.join(self.data, "pictures", KEY, "original")))
        self.assertTrue(os.path.exists(os.path.join(self.data, "pictures", KEY, "mine/aa.png")))

    def test_livery_moved_in_the_update(self):
        self.fill()
        self.save()
        self.machine("two")
        root = self.livery()
        os.rename(os.path.join(root, LIV), os.path.join(root, os.path.dirname(LIV), "crimson"))
        before = tree(root)
        out = self.restore(["pictures", "names"])
        self.assertEqual(set(tree(root)), set(before))
        self.assertEqual(len(out.notes), 2)

    def test_switched_off_addon(self):
        self.fill()
        self.save()
        self.machine("two")
        self.livery()
        off = os.path.join(core.disabled_path(self.c), "red-pack")
        os.makedirs(os.path.dirname(off))
        os.rename(os.path.join(self.c, "red-pack"), off)
        self.restore()
        self.assertIn(b"My Red", read(os.path.join(off, LIV, "livery.cfg")))
        # switched on before the undo: found where it is now
        os.rename(off, os.path.join(self.c, "red-pack"))
        self.assertEqual(backup.undo_last(self.c), [])
        self.assertIn(b'"Red"', read(os.path.join(self.c, "red-pack", LIV, "livery.cfg")))
        self.assertFalse(os.path.exists(off))
        self.layout_ok(os.path.join(self.c, "red-pack"))

    def test_undo_leaves_an_updated_addon_alone(self):
        self.fill()
        self.save()
        self.machine("two")
        self.livery()
        self.restore()
        root = self.livery("Red Pack 2", "Red v2", PNG + b"author v2")
        before = tree(root)
        self.assertIn("red-pack", backup.undo_last(self.c))
        self.assertEqual(tree(root), before)
        self.assertEqual(core.load_settings(), {})

    def test_updated_maddog_keeps_its_new_settings(self):
        self.fill()
        self.save()
        self.machine("two")
        ini = self.maddog(0, 10, "NewOne=7\r\n")
        self.restore(["maddog"])
        self.assertEqual(read(ini), (INI.format(1, 80) + "NewOne=7\r\n").encode())
        self.layout_ok(os.path.join(self.c, core.MADDOG_PKG))

    def test_converted_kept_here_wins(self):
        self.fill()
        self.save()
        write(os.path.join(self.data, "converted/me-jet-livery-blue/original/blue-2020/tex/a.dds"), b"newer")
        out = self.restore(["converted"])
        self.assertEqual(read(os.path.join(self.data, "converted/me-jet-livery-blue/original/blue-2020/tex/a.dds")), b"newer")
        self.assertIn("already here", out.notes[0])


class PathTest(Base):
    def test_other_community_path(self):
        core.save_settings(community_path=self.c)
        self.save()
        old = self.c
        self.machine("two")
        self.restore()                      # it exists here: used
        self.assertEqual(core.load_settings()["community_path"], old)
        self.machine("three")
        shutil.rmtree(os.path.join(self.tmp, "one"))
        out = self.restore()
        self.assertNotIn("community_path", core.load_settings())
        self.assertEqual(core.community_path(), self.c)
        self.assertIn("isn't on this computer", out.notes[0])

    def test_only_a_community_folder(self):
        self.assertFalse(backup.usable_community(self.tmp))

    def test_programs_flagged(self):
        self.fill()
        self.save()
        self.machine("two")
        os.remove(self.tool)
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual([(p.name, p.args, p.starts, p.found, p.linux) for p in b.programs],
                             [("Helper", "--quiet", True, False, False), ("Tool", "", True, False, True)])
        self.assertEqual(sum("isn't on this computer" in n for n in self.restore().notes), 2)
        self.assertEqual(len(companions.linux_programs()), 1)


class FailureTest(Base):
    def test_midway_rolls_back(self):
        self.fill()
        self.save()
        for name in ("_restore_exe", "_restore_names", "_restore_converted"):
            self.machine("m" + name)
            self.livery()
            self.maddog(0, 10)
            core.save_settings(picture_size="small")
            before = tree(self.top)
            real = getattr(backup, name)

            def boom(*a, real=real):
                real(*a)
                raise OSError("disk full")
            with mock.patch.object(backup, name, boom), self.assertRaisesRegex(backup.BackupError, "put back"):
                self.restore()
            self.assertEqual(tree(self.top), before)
            self.assertIsNone(backup.last_restore())

    def test_each_write_failing(self):
        """Fail at the first, second, third… file change."""
        self.fill()
        self.save()
        for n in range(200):
            self.machine(f"w{n}")
            self.livery()
            self.maddog(0, 10)
            before = tree(self.top)
            left, real = [n], backup.Journal.track

            def track(j, path, **kw):
                left[0] -= 1
                if left[0] < 0:
                    raise OSError("full")
                return real(j, path, **kw)
            try:
                with mock.patch.object(backup.Journal, "track", track):
                    self.restore()
            except backup.BackupError:
                self.assertEqual(tree(self.top), before, n)
            else:
                break
        self.assertGreater(n, 10)

    def test_interrupted_restore_can_be_undone(self):
        self.fill()
        self.save()
        self.machine("two")
        self.livery()
        before = tree(self.top)
        with mock.patch.object(backup, "_restore_converted", side_effect=OSError), \
                mock.patch.object(backup.Journal, "undo", side_effect=backup.BackupError("crash")), \
                self.assertRaises(backup.BackupError):
            self.restore()
        self.assertTrue(backup.last_restore()[2])
        with self.assertRaisesRegex(backup.BackupError, "interrupted"):
            self.restore()
        backup.undo_last(self.c)
        self.assertEqual(tree(self.top), before)

    def test_damaged_file(self):
        self.fill()
        self.save()
        raw = bytearray(read(self.file))
        at = raw.index(PNG)
        raw[at + 9] ^= 1
        write(self.file, bytes(raw))
        self.machine("two")
        self.livery()
        before = tree(self.top)
        with self.assertRaisesRegex(backup.BackupError, "damaged"):
            self.restore()
        self.assertEqual(tree(self.top), before)


class CancelAndFullDiskTest(Base):
    def target(self, name):
        self.machine(name)
        self.livery()
        self.maddog(0, 10)
        core.save_settings(picture_size="small")
        return tree(self.top)

    def test_cancel_at_every_step(self):
        self.fill()
        self.save()
        for n in range(500):
            before = self.target(f"c{n}")
            left = [n]

            def cancelled():
                left[0] -= 1
                return left[0] < 0
            try:
                with backup.open_backup(self.file) as b:
                    backup.restore(b, tuple(backup.PARTS), cancelled=cancelled)
            except backup.Cancelled:
                self.assertEqual(tree(self.top), before, n)
                self.assertIsNone(backup.last_restore())
                self.assertFalse(os.path.exists(os.path.join(self.data, "restore-staging")))
            else:
                break
        self.assertGreater(n, 8)

    def test_half_written_copy_leaves_nothing(self):
        self.fill()
        self.save()
        before = self.target("h")

        def part(src, dst, **kw):
            with open(dst, "wb") as fh:
                fh.write(b"half")
            raise OSError(28, "No space left on device")
        with mock.patch.object(backup.shutil, "copyfile", part), \
                self.assertRaisesRegex(backup.BackupError, "put back"):
            self.restore()
        self.assertEqual(tree(self.top), before)

    def test_failed_rollback_stays_undoable(self):
        self.fill()
        self.save()
        before = self.target("r")

        def boom(*a):
            raise OSError(28, "No space left on device")
        with mock.patch.object(backup, "_restore_converted", boom), \
                mock.patch.object(backup.shutil, "copy2", self.copy_then_fail(boom)), \
                self.assertRaises(backup.Incomplete):
            self.restore()
        self.assertTrue(backup.last_restore()[2])
        backup.undo_last()
        self.assertEqual(tree(self.top), before)

    def copy_then_fail(self, boom):
        """copy2 that works while the journal saves copies, and fails while putting them back."""
        real = shutil.copy2

        def copy(src, dst, **kw):
            if dst.endswith(".mlm-tmp"):
                boom()
            return real(src, dst, **kw)
        return copy

    def test_journal_that_cannot_start_leaves_nothing(self):
        self.fill()
        self.save()
        before = self.target("j")
        with mock.patch.object(backup.Journal, "_line", side_effect=OSError(28, "full")), \
                self.assertRaises(backup.BackupError):
            self.restore()
        self.assertEqual(tree(self.top), before)
        self.assertIsNone(backup.last_restore())

    def test_settings_survive_a_full_disk(self):
        core.save_settings(picture_size="large")
        with mock.patch.object(core.os, "replace", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            core.save_settings(picture_size="small")
        self.assertEqual(core.load_settings()["picture_size"], "large")
        self.assertEqual(os.listdir(self.cfg), ["settings.json"])


class UntrustedTest(Base):
    def make(self, files, manifest=None):
        m = {"format": 1, "addons": [], "pictures": {}}
        m.update(manifest or {})
        with zipfile.ZipFile(self.file, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            for name, data in files:
                z.writestr(name, data)

    def refused(self, files, manifest=None, text=""):
        self.make(files, manifest)
        with self.assertRaisesRegex(backup.BackupError, text):
            backup.open_backup(self.file, self.c)

    def test_bad_names(self):
        for bad in ("/etc/passwd", "../x", "names/../../x.json", "names/..\\x.json", "C:/x", "surprise.txt",
                    "pictures/a/b/mine/x.sh", "applied/a/b/../../../x.png", "applied/a/b//x.png",
                    "converted/a/original/b/run.exe", "converted/../original/b/c", "converted/a/x",
                    "backups/other", "names/a.json/", "converted/a/original/b/./c", "settings.json\n"):
            with self.subTest(bad):
                self.refused([(bad, "x")], text="doesn't belong")

    def test_links_and_doubles(self):
        link = zipfile.ZipInfo("names/a.json")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.refused([(link, "/etc/passwd")], text="doesn't belong")
        with self.assertWarns(UserWarning):
            self.refused([("settings.json", "{}"), ("settings.json", "{}")], text="twice")

    def test_too_large(self):
        with mock.patch.object(backup, "_PATTERNS", [(rx, p, 100 if p != "manifest" else n)
                                                     for rx, p, n in backup._PATTERNS]):
            self.refused([("settings.json", " " * 101)], text="too large")
        with mock.patch.object(backup, "MAX_FILES", 1):
            self.refused([("settings.json", "{}")], text="too many")

    def test_formats(self):
        self.refused([], {"format": backup.FORMAT + 1}, "newer version")
        for bad in (0, "1", None, True):
            self.refused([], {"format": bad}, "isn't a backup")
        write(self.file, "not a zip")
        with self.assertRaisesRegex(backup.BackupError, "isn't a backup"):
            backup.open_backup(self.file, self.c)

    def test_exe_xml(self):
        self.refused([("sim/exe.xml", "<nope")], text="valid XML")
        self.refused([("sim/exe.xml", '<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>')], text="normal")
        self.make([("sim/exe.xml", "<a><odd><path>C:\\x.exe</path></odd></a>")])     # unusual tags are listed too
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual([p.path for p in b.programs], ["C:\\x.exe"])

    def test_values_are_cleaned(self):
        root = self.livery()
        rec = {"package": "red-pack", "file": LIV + "/livery.cfg", "original": "Red", "renamed_to": 'A"\n[B]'}
        self.make([("settings.json", json.dumps({
            "evil": 1, "picture_size": 3, "profiles": {"p": {"enabled": ["../x", "ok"]}, "q": 1},
            "linux_programs": [{"path": "relative"}, {"path": "/a\nb"}, {"path": "/ok", "with_msfs": "yes"}]})),
            ("names/a.json", json.dumps(dict(rec, renamed_to="A\n[B]"))),
            ("names/b.json", json.dumps(dict(rec, file="../../x/livery.cfg"))),
            ("names/c.json", json.dumps(dict(rec, file="other.cfg"))),
            ("names/d.json", json.dumps(dict(rec, renamed_to='Fine"[x]')))])
        with backup.open_backup(self.file, self.c) as b:
            self.assertEqual(b.settings, {"profiles": {"p": {"enabled": ["ok"], "disabled": []}},
                                          "linux_programs": [{"name": "ok", "path": "/ok"}]})
            self.assertEqual([r["renamed_to"] for r in b.names], ["Finex"])
            backup.restore(b, ["names"], self.c)
        self.assertIn(b'"Finex"', read(os.path.join(root, LIV, "livery.cfg")))

    def test_fake_picture_and_linked_folder(self):
        root = self.livery()
        pics = {"pictures": {KEY: {"package": "red-pack", "targets": [THUMB]}}}
        self.make([(f"applied/{KEY}/{THUMB}", "#!/bin/sh")], pics)
        before = tree(root)
        with self.assertRaisesRegex(backup.BackupError, "isn't an image"):
            self.restore()
        self.assertEqual(tree(root), before)
        self.make([(f"applied/{KEY}/{THUMB}", PNG)], pics)
        outside = os.path.join(self.tmp, "outside")
        shutil.move(os.path.join(root, LIV, "thumbnail"), outside)
        os.symlink(outside, os.path.join(root, LIV, "thumbnail"))
        self.restore()
        self.assertEqual(read(os.path.join(outside, "thumbnail.png")), PNG + b"author")

    def test_converted_note_must_match(self):
        self.refused([("converted/a/record.json", '{"package": "a", "original": "../b"}')], text="damaged")
        self.refused([("converted/a/original/b/c", "x")], text="missing")


if __name__ == "__main__":
    unittest.main()
