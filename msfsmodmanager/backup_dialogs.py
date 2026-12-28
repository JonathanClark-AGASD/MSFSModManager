"""The Back Up and Restore dialogs (the work itself is in backup.py)."""
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import backup, companions, core  # noqa: E402

esc = GLib.markup_escape_text


def _row(title, subtitle="", icon=None):
    row = Adw.ActionRow(title=esc(title), subtitle=esc(subtitle))
    if icon:
        row.add_prefix(Gtk.Image(icon_name=icon))
    return row


def _pill(text, css):
    lab = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    for c in ("caption", css):
        lab.add_css_class(c)
    return lab


def _real_path(path):
    """Where a file is for the user: the sandbox's file chooser hands out stand-in paths."""
    try:
        return companions.host_path(path)
    except core.InstallError:
        return os.path.basename(path)


def _filters():
    f = Gtk.FileFilter(name=f"Backups (*{backup.EXT})")
    f.add_pattern("*" + backup.EXT)
    out = Gio.ListStore.new(Gtk.FileFilter)
    out.append(f)
    return out


class _Dialog(Adw.Dialog):
    """A page of rows with one main button, and a progress page while something runs."""

    def __init__(self, win, title):
        super().__init__(title=title, content_width=620, content_height=640)
        self.win = win
        self.view = Adw.ToolbarView()
        self.head = Adw.HeaderBar()
        self.view.add_top_bar(self.head)
        self.set_child(self.view)
        self.stopped = False

    def show_page(self, groups, buttons=()):
        self.set_can_close(True)
        self.head.set_show_end_title_buttons(True)
        page = Adw.PreferencesPage()
        for g in groups:
            page.add(g)
        self.view.set_content(page)
        self._bottom(buttons)

    def _bottom(self, buttons):
        if getattr(self, "bar", None):
            self.view.remove(self.bar)
        self.bar = None
        if buttons:
            self.bar = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=10, margin_bottom=14, margin_end=18)
            for label, css, cb in buttons:
                b = Gtk.Button(label=label)
                if css:
                    b.add_css_class(css)
                b.connect("clicked", lambda _b, cb=cb: cb())
                self.bar.append(b)
                self.main_button = b
            self.view.add_bottom_bar(self.bar)

    def show_busy(self, text, can_stop=False):
        """A progress page; the dialog stays open until the work is done."""
        self.set_can_close(False)
        self.head.set_show_end_title_buttons(False)
        self.stopped = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER,
                      margin_start=48, margin_end=48)
        box.append(Adw.Spinner(width_request=36, height_request=36))
        box.append(Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER))
        self.progress_bar = Gtk.ProgressBar()
        box.append(self.progress_bar)
        self.view.set_content(box)

        def stop():
            self.stopped = True
            self.main_button.set_sensitive(False)
        self._bottom([("Cancel", None, stop)] if can_stop else ())

    def on_progress(self, frac):
        """From the worker thread. Skips most calls: a big file reports thousands of steps."""
        if frac >= 1 or frac - getattr(self, "_last", 0) >= 0.01 or frac < getattr(self, "_last", 0):
            self._last = frac
            GLib.idle_add(lambda: (self.progress_bar.set_fraction(frac), False)[1])

    def run(self, work, done):
        """work() in a thread, then done(result, error message) here."""
        def thread():
            try:
                res = (work(), "")
            except (core.InstallError, OSError) as e:
                res = (None, str(e) or type(e).__name__)
            except Exception as e:                  # keep the app alive, show what happened
                res = (None, f"unexpected error: {type(e).__name__}: {e}")
            GLib.idle_add(lambda: (done(*res), False)[1])
        threading.Thread(target=thread, daemon=True).start()

    def problem(self, heading, body, then):
        """A failure, with a way on."""
        grp = Adw.PreferencesGroup()
        grp.add(Adw.StatusPage(icon_name="dialog-warning-symbolic", title=heading, description=esc(body)))
        self.show_page([grp], [("Close", None, self.close), then] if then else [("Close", None, self.close)])


class BackupDialog(_Dialog):
    def __init__(self, win):
        super().__init__(win, "Back Up")
        self.show_busy("Looking at what there is to back up…")
        self.run(backup.sizes, self._ready)

    def _ready(self, sizes, error):
        if error:
            return self.problem("Can't back up", error, None)
        self.small, self.large, self.count = sizes
        self._options()

    def _options(self):
        what = Adw.PreferencesGroup(title="What Is Saved")
        what.add(_row("Your settings", "Preferences, add-on profiles and side programs, with their start options",
                      "emblem-system-symbolic"))
        what.add(_row("Your changes to add-ons", "New names, chosen pictures, and the originals of both",
                      "document-edit-symbolic"))
        what.add(_row("Sim files the app changes", "exe.xml (the programs MSFS starts) and the Maddog X settings",
                      "text-x-generic-symbolic"))
        self.originals = Adw.SwitchRow(title="Originals of converted liveries", active=self.count > 0,
                                       sensitive=self.count > 0)
        self.originals.set_subtitle(
            f"{self.count} {'livery' if self.count == 1 else 'liveries'}, {core.human_size(self.large)} before "
            "packing. Revert needs these: without them a livery can't go back to its 2020 version"
            if self.count else "No converted liveries")
        self.originals.connect("notify::active", lambda *_: self._size())
        what.add(self.originals)
        self.size_row = _row("Size")
        self.size_label = Gtk.Label(css_classes=["dim-label"])
        self.size_row.add_suffix(self.size_label)
        what.add(self.size_row)
        self._size()
        note = Adw.PreferencesGroup(title="What Isn't")
        note.add(_row("The add-ons themselves", "The backup holds only a list of them. Keep your downloads, or "
                      "install the add-ons again before you restore", "dialog-information-symbolic"))
        self.show_page([what, note], [("Save Backup…", "suggested-action", self.choose)])

    def _size(self):
        self.size_label.set_label("At most " + core.human_size(self.small + self.large * self.originals.get_active()))

    def choose(self):
        dlg = Gtk.FileDialog(title="Save the backup", modal=True, initial_name=backup.default_name(),
                             filters=_filters())
        docs = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS)
        if docs:
            dlg.set_initial_folder(Gio.File.new_for_path(docs))

        def done(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return
            if path:
                self.save(path)
            else:
                self.win.toast("Choose a folder on this computer or a connected drive")
        dlg.save(self.win, None, done)

    def save(self, path):
        include = self.originals.get_active()
        self.show_busy("Saving the backup…", can_stop=True)

        def done(saved, error):
            if self.stopped and not saved:
                self._options()
                self.originals.set_active(include)
                self.win.toast("Backup cancelled")
            elif error:
                self.problem("The backup wasn't saved", error, ("Try Again", "suggested-action", self._options))
            else:
                self._saved(saved)
        self.run(lambda: backup.create(path, include, progress=self.on_progress, cancelled=lambda: self.stopped), done)

    def _saved(self, saved):
        grp = Adw.PreferencesGroup(title="Backup Saved")
        row = _row(os.path.basename(_real_path(saved.path)), os.path.dirname(_real_path(saved.path)),
                   "object-select-symbolic")
        row.set_subtitle_selectable(True)
        row.add_suffix(Gtk.Label(label=core.human_size(saved.size), css_classes=["dim-label"]))
        grp.add(row)
        grp.add(_row("Keep a copy somewhere else", "On another drive or computer, so it survives a reinstall"))
        groups = [grp]
        if saved.skipped:
            left = Adw.PreferencesGroup(title="Left Out", description="Links, programs and files that can't be read")
            for name in saved.skipped[:20]:
                left.add(_row(name))
            groups.append(left)
        self.show_page(groups, [("Done", "suggested-action", self.close)])


class RestoreDialog(_Dialog):
    def __init__(self, win, path=None):
        super().__init__(win, "Restore")
        self.backup = None
        self.connect("closed", lambda *_: self._drop())
        if path:
            self.open(path)
        else:
            self._start()

    def _drop(self):
        if self.backup:
            self.backup.close()
        self.backup = None

    def _start(self):
        self._drop()
        grp = Adw.PreferencesGroup(
            description="Restore settings, renames, pictures and side programs from a backup file. "
                        "Install your add-ons first: names and pictures are put back into the add-ons themselves.")
        pick = Adw.ButtonRow(title="Choose a Backup…", start_icon_name="document-open-symbolic")
        pick.connect("activated", lambda *_: self.choose())
        grp.add(pick)
        groups = [grp]
        last = backup.last_restore()
        if last:
            when, made, broken = last
            g = Adw.PreferencesGroup(title="Last Restore")
            row = _row("The last restore was interrupted" if broken else f"Restored {when}",
                       "Undo it to put everything back as it was" if broken else f"From the backup of {made}")
            b = Gtk.Button(label="Undo…", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_: self.confirm_undo())
            row.add_suffix(b)
            g.add(row)
            groups.append(g)
        self.show_page(groups)

    def choose(self):
        dlg = Gtk.FileDialog(title="Choose a backup", modal=True, filters=_filters())

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            if path:
                self.open(path)
        dlg.open(self.win, None, done)

    def open(self, path):
        self.show_busy("Checking the backup…")

        def done(b, error):
            if error:
                self.problem("Can't use this file", error, ("Choose Another", "suggested-action", self._start))
                return
            self.backup = b
            self._contents()
        self.run(lambda: backup.open_backup(path), done)

    def _detail(self, part):
        b, n = self.backup, self.backup.counts[part]
        if part == "settings":
            p = len(b.settings.get("profiles", {}))
            text = f"{p} {'profile' if p == 1 else 'profiles'}. Replaces the ones here now"
            path = b.settings.get("community_path")
            if path and path != core.community_path():
                text += f". Community folder: {path}" if backup.usable_community(path) else \
                    ". Its Community folder isn't on this computer, so yours is kept"
            return text
        if part == "controls":
            axes = sum(map(len, b.axes.values()))
            return f"{len(b.notes)} {'note' if len(b.notes) == 1 else 'notes'}, {len(b.checkups)} saved " \
                   f"{'check-up' if len(b.checkups) == 1 else 'check-ups'}, " \
                   f"{axes} control {'name' if axes == 1 else 'names'}, {len(b.stops)} throttle " \
                   f"{'calibration' if len(b.stops) == 1 else 'calibrations'}. Added to the ones here now"
        if part == "linux":
            return f"{n} {'program' if n == 1 else 'programs'}. Replaces the list here now"
        if part == "exe":
            k = sum(not p.linux for p in b.programs)
            return f"{k} {'program' if k == 1 else 'programs'}. Replaces the sim's list"
        if part == "maddog":
            return "Set in the installed Maddog X" if backup.maddog_ini() else "The Maddog X isn't installed here"
        if part == "converted":
            return f"{n} {'livery' if n == 1 else 'liveries'}, {core.human_size(b.bytes.get(part, 0))}. Needed for Revert"
        return {"names": f"{n} changed {'name' if n == 1 else 'names'}",
                "pictures": f"{n} {'picture' if n == 1 else 'pictures'}"}[part] + ", put back into installed add-ons"

    def _contents(self):
        b = self.backup
        if not b.parts:
            return self.problem("Nothing to restore", "This backup holds only a list of add-ons.",
                                ("Choose Another", "suggested-action", self._start))
        m = b.manifest
        grp = Adw.PreferencesGroup(title=esc(f"Backup of {m['created'] or 'unknown date'}"),
                                   description=esc(f"Made by version {m['app_version'] or '?'}, with "
                                                   f"{len(m['addons'])} add-ons installed. Choose what to restore."))
        self.rows = {}
        for part in b.parts:
            row = Adw.SwitchRow(title=esc(backup.PARTS[part]), subtitle=esc(self._detail(part)), active=True)
            row.connect("notify::active", lambda *_: self._update())
            self.rows[part] = row
            grp.add(row)
        groups = [grp]
        self.program_rows = []
        if b.programs:
            self.program_group = Adw.PreferencesGroup(
                title="Programs in This Backup",
                description="Restoring puts these on your side program lists. Restore them only if you know them.")
            for p in b.programs:
                row = _row(p.name, f"{p.path} {p.args}".strip(), "application-x-executable-symbolic")
                row.set_subtitle_selectable(True)
                if not p.found:
                    row.add_suffix(_pill("Not on this computer", "warning"))
                if p.starts:
                    row.add_suffix(_pill("Starts with MSFS", "accent"))
                self.program_rows.append((p, row))
                self.program_group.add(row)
            groups.append(self.program_group)
        if b.missing:
            g = Adw.PreferencesGroup(title="Add-ons")
            ex = Adw.ExpanderRow(title=f"{len(b.missing)} not installed here",
                                 subtitle="A backup doesn't contain add-ons. Install them first to get their "
                                          "names and pictures back")
            for a in b.missing[:300]:
                ex.add_row(_row(a["title"], " ".join(x for x in (a["name"], a["version"]) if x)))
            g.add(ex)
            groups.append(g)
        self.show_page(groups, [("Restore…", "suggested-action", self.confirm)])
        self._update()

    def chosen(self):
        return [p for p, row in self.rows.items() if row.get_active()]

    def _programs(self):
        parts = self.chosen()
        return [p for p in self.backup.programs if ("linux" if p.linux else "exe") in parts]

    def _update(self):
        shown = self._programs()
        for p, row in self.program_rows:
            row.set_visible(p in shown)
        if self.program_rows:
            self.program_group.set_visible(bool(shown))
        self.main_button.set_sensitive(bool(self.chosen()))

    def confirm(self):
        if core.sim_running():
            self.win.toast("Close MSFS first")
            return
        parts, programs = self.chosen(), self._programs()
        text = "\n".join("• " + backup.PARTS[p] for p in parts)
        if programs:
            text += "\n\nPrograms put on your lists:\n" + "\n".join(
                f"• {p.name}" + (" (starts with MSFS)" if p.starts else "") + ("" if p.found else ", not on this computer")
                for p in programs)
        dlg = Adw.AlertDialog(heading="Restore from this backup?",
                              body="The current state is saved first, so you can undo this. It changes:")
        dlg.set_extra_child(Gtk.Label(label=text, xalign=0, wrap=True))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("restore", "Restore")
        dlg.set_response_appearance("restore", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.connect("response", lambda _d, r: r == "restore" and self.restore(parts))
        dlg.present(self)

    def restore(self, parts):
        self.show_busy("Restoring…", can_stop=True)
        b = self.backup

        def done(out, error):
            self.win.after_restore()
            if error and failed[0]:
                self.problem("Not everything could be put back",
                             f"{error}\n\nFree some space or fix the problem, then undo the restore.",
                             ("Undo…", "suggested-action", self.confirm_undo))
            elif error:
                self.problem("Restore cancelled" if self.stopped else "Nothing was restored",
                             "Everything is as it was before." if self.stopped else error,
                             ("Back", "suggested-action", self._contents))
            else:
                self._summary(out)
        failed = [False]                        # True: the rollback itself didn't finish

        def work():
            try:
                return backup.restore(b, parts, progress=self.on_progress, cancelled=lambda: self.stopped)
            except backup.Incomplete:
                failed[0] = True
                raise
        self.run(work, done)

    def _summary(self, out):
        grp = Adw.PreferencesGroup(title="Restored")
        for line in out.done:
            grp.add(_row(line, icon="object-select-symbolic"))
        if not out.done:
            grp.add(_row("Nothing could be restored on this computer"))
        groups = [grp]
        if out.notes:
            g = Adw.PreferencesGroup(title="Good to Know")
            for line in out.notes:
                g.add(_row(line, icon="dialog-information-symbolic"))
            groups.append(g)
        if out.missing:
            g = Adw.PreferencesGroup(title="Add-ons Not Installed Here",
                                     description="They were installed when the backup was made. Once they're back, "
                                                 "restore again to get their names and pictures.")
            for a in out.missing[:300]:
                g.add(_row(a["title"], " ".join(x for x in (a["name"], a["version"]) if x)))
            groups.append(g)
        self.show_page(groups, [("Undo", None, self.undo), ("Done", "suggested-action", self.close)])

    def confirm_undo(self):
        dlg = Adw.AlertDialog(
            heading="Undo the last restore?",
            body="Settings, program lists, names and pictures go back to how they were before it. Changes you "
                 "made to settings and program lists since then are lost. Add-ons you updated or changed since "
                 "are left as they are.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("undo", "Undo Restore")
        dlg.set_response_appearance("undo", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.connect("response", lambda _d, r: r == "undo" and self.undo())
        dlg.present(self)

    def undo(self):
        self.show_busy("Undoing the restore…")

        def done(left, error):
            self.win.after_restore()
            if error:
                self.problem("Couldn't undo", error, ("Back", None, self._start))
                return
            self.close()
            self.win.toast("Restore undone" + (". Changed since, so left alone: " + ", ".join(left) if left else ""))
        self.run(backup.undo_last, done)
