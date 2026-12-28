"""Controls tab (mixin for Window): the sim's control layouts, notes about them, controller check-ups."""
import os
import time
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gio, Gtk  # noqa: E402

from . import aircraft  # noqa: E402
from . import controls  # noqa: E402
from . import core  # noqa: E402
from . import throttles  # noqa: E402
from .checkup_dialog import CheckupDialog  # noqa: E402
from .controls_dialogs import CompareDialog, CopyDialog, LayoutDialog, NoteDialog  # noqa: E402
from .throttle_dialog import ThrottleDialog  # noqa: E402
from .widgets import plural  # noqa: E402

esc = GLib.markup_escape_text


def _button(icon, tip, on_click):
    b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
    b.add_css_class("flat")
    b.connect("clicked", lambda *_: on_click())
    return b


class ControlsTabMixin:
    def _build_controls_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.control_device, self.control_menu = "all", None
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        self.control_status = Gtk.Label(hexpand=True, xalign=0, valign=Gtk.Align.CENTER)
        self.control_status.add_css_class("dim-label")
        bar.append(self.control_status)
        for name, fn in (("save-controls", self.save_controls_copy), ("compare-controls", self.open_controls_copy)):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda _a, _v, fn=fn: fn())
            self.add_action(act)
        menu = Gio.Menu()
        menu.append("Save a Copy of All Layouts…", "win.save-controls")
        menu.append("Compare with a Copy…", "win.compare-controls")
        bar.append(Gtk.MenuButton(label="Copies", menu_model=menu, valign=Gtk.Align.START,
                                  tooltip_text="Keep a copy of your layouts, and see what changed since"))
        check = Gtk.Button(label="Check a Controller…", valign=Gtk.Align.START,
                           tooltip_text="Look for drift, flickering, interference and worn buttons")
        check.connect("clicked", lambda *_: CheckupDialog(self).present(self))
        bar.append(check)
        side, self.control_search = self._search_side("Search names, actions, notes", self._apply_control_search,
                                                      switch=False)
        bar.append(side)
        page.append(bar)
        self.control_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                   margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
        page.append(Gtk.ScrolledWindow(child=Adw.Clamp(child=self.control_box, maximum_size=1000), vexpand=True))
        outer, self.control_menu_box = self._with_side_menu(page)
        return outer

    def _read_controls(self):
        self.throttle_setups = throttles.setups()
        self.layouts = controls.layouts()
        self.control_notes, self.lost_notes = controls.match_notes(self.layouts, controls.load_notes())

    def refresh_controls(self):
        """After a note changed: this tab, and the aircraft rows that mention layouts."""
        self._read_controls()
        self._fill_controls()
        self._fill_aircraft()

    def controls_text(self, package):
        """"Controls: …" for an aircraft with layouts marked as used for it, else ""."""
        names = [f"{lay.name} ({lay.device})" for lay in self.layouts
                 if package in self.control_notes.get(lay.file, {}).get("aircraft", ())]
        return "Controls: " + ", ".join(names) if names else ""

    def aircraft_choices(self):
        """{key: name} of what a layout can be used for."""
        mine = {a.package.name: a.package.title for a in aircraft.installed_aircraft(self.packages, self.liveries)}
        stock = {f"stock:{s.package_id}": s.name for s in aircraft.default_aircraft()} if core.community_path() else {}
        return {**dict(sorted(mine.items(), key=lambda i: i[1].lower())),
                **dict(sorted(stock.items(), key=lambda i: i[1].lower()))}

    def _fill_controls(self):
        while (child := self.control_box.get_first_child()) is not None:
            self.control_box.remove(child)
        self._control_rows = []
        devices = list(dict.fromkeys(lay.device for lay in self.layouts))
        if self.control_device not in devices:
            self.control_device = "all"
        self.control_status.set_label(plural(len(self.layouts), "layout", "layouts"))
        self.control_menu = self._side_menu(self.control_menu_box, [
            {"key": "all", "label": "All controllers", "icon": "mlm-gaming-symbolic", "count": len(self.layouts)},
            *({"key": d, "label": d, "count": sum(lay.device == d for lay in self.layouts),
               "header": "Layouts for" if d == devices[0] else None} for d in devices)],
            self.control_device, self._on_control_menu)
        if self.lost_notes:
            self._add_lost_notes()
        if not self.layouts:
            grp = Adw.PreferencesGroup()
            grp.add(Adw.ActionRow(title="No control layouts found",
                                  subtitle="MSFS saves one here once you change a control in its settings and close it"))
            self.control_box.append(grp)
        if self.throttle_setups:
            self._add_throttles()
        choices = self.aircraft_choices() if any(n["aircraft"] for n in self.control_notes.values()) else {}
        for i, d in enumerate(devices):
            grp = Adw.PreferencesGroup(title=esc(d), description="As saved by MSFS. This page never changes them; "
                                       "choose and edit layouts in the sim." if i == 0 else None)
            for lay in self.layouts:
                if lay.device == d:
                    row = self._layout_row(lay, choices)
                    grp.add(row)
                    self._control_rows.append((grp, row))
            self.control_box.append(grp)
        self._apply_control_search()

    def _layout_row(self, lay, choices):
        n = self.control_notes.get(lay.file)
        lines = [f"{lay.kind} · {lay.summary}"]
        if n and n["note"]:
            lines.append(n["note"])
        used = [choices.get(p, p.removeprefix("stock:")) for p in n["aircraft"]] if n else []
        if used:
            lines.append("Used for: " + ", ".join(used))
        row = Adw.ActionRow(title=esc(lay.name), activatable=True, tooltip_text="Show what every control does")
        row.set_subtitle("\n".join([esc(lines[0])] + [f"<b>{esc(x)}</b>" for x in lines[1:]]))
        row.connect("activated", lambda *_: LayoutDialog(self, lay).present(self))
        row.add_suffix(_button("mlm-document-edit-symbolic", "Note, and what it's used for",
                               lambda: NoteDialog(self, lay, n).present(self)))
        if len(self.layouts) > 1:
            row.add_suffix(_button("mlm-list-symbolic", "Compare with another layout",
                                   lambda: CompareDialog(self, lay).present(self)))
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        row.search_text = " ".join([lay.text, *lines[1:]]).lower()
        row.device = lay.device
        return row

    def _add_throttles(self):
        grp = Adw.PreferencesGroup(title="Throttle Stops")
        for s in self.throttle_setups:
            bad = throttles.problems(s.values)
            using = next((k["name"] for k in throttles.saved(s.package) if k["values"] == s.values), None)
            row = Adw.ActionRow(title=esc(s.name), activatable=True, tooltip_text="Set idle, climb, TO GA and the other stops",
                                subtitle=esc(bad[0] if bad else f"In use: {using}" if using else f"Set {s.when}"))
            if bad:
                row.add_prefix(Gtk.Image(icon_name="mlm-dialog-warning-symbolic", css_classes=["warning"]))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_, s=s: ThrottleDialog(self, s).present(self))
            row.search_text, row.device = f"throttle stops detents {s.name}".lower(), None
            grp.add(row)
            self._control_rows.append((grp, row))
        self.control_box.append(grp)

    def _add_lost_notes(self):
        grp = Adw.PreferencesGroup(title="Notes Without a Layout",
                                   description="Their layout was deleted, or it's not clear which one they belong to.")
        for n in self.lost_notes:
            row = Adw.ActionRow(title=esc(n["note"] or n["name"]),
                                subtitle=esc(f"Was for {n['name']} ({n['kind']}), {n['device']}"))
            fits = [lay for lay in self.layouts if lay.device == n["device"] and lay.file not in self.control_notes]
            if fits:
                move = Gtk.Button(label="Move to…", valign=Gtk.Align.CENTER)
                move.connect("clicked", lambda *_, n=n, fits=fits: self._move_note(n, fits))
                row.add_suffix(move)
            row.add_suffix(_button("user-trash-symbolic", "Delete note", lambda n=n: self._drop_note(n)))
            grp.add(row)
        self.control_box.append(grp)

    def _move_note(self, note, fits):
        dlg = Adw.AlertDialog(heading="Which layout is this note for?", body=note["note"] or note["name"])
        drop = Gtk.DropDown.new_from_strings([f"{lay.name} ({lay.kind})" for lay in fits])
        dlg.set_extra_child(drop)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("move", "Move")
        dlg.set_response_appearance("move", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "move" and self.write_note(
            fits[drop.get_selected()], note["note"], note["aircraft"], note))
        dlg.present(self)

    def write_note(self, lay, note, used, replacing=None):
        try:
            controls.set_note(lay, note, used, replacing)
        except OSError as e:
            self.toast(f"Couldn't save the note: {e}")
        self.refresh_controls()

    def _drop_note(self, note):
        try:
            controls.forget_note(note)
        except OSError as e:
            self.toast(f"Couldn't delete the note: {e}")
        self.refresh_controls()

    def _on_control_menu(self, key):
        self.control_device = key
        self._apply_control_search()

    def _apply_control_search(self):
        q = self._query(self.control_search)
        groups = {}
        for grp, row in getattr(self, "_control_rows", []):
            hit = q in row.search_text and self.control_device in ("all", row.device)
            row.set_visible(hit)
            groups[grp] = groups.get(grp, False) or hit
        for grp, hit in groups.items():
            grp.set_visible(hit)
        self._show_miss(self.control_box, self.control_search, bool(q) and not any(groups.values()),
                        "layouts", self.control_device != "all")

    # ---------------- copies

    @staticmethod
    def _copy_filter(dlg):
        f = Gtk.FileFilter(name="Copies of control layouts")
        f.add_pattern("*" + controls.COPY_EXT)
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(f)
        dlg.set_filters(store)
        return dlg

    def save_controls_copy(self):
        def done(d, res):
            try:
                path = d.save_finish(res).get_path()
            except GLib.Error:
                return                          # cancelled
            try:
                n = controls.save_copy(path)
                self.toast(f"Saved {plural(n, 'layout', 'layouts')} to {os.path.basename(path)}")
            except (core.InstallError, OSError) as e:
                self.toast(f"Couldn't save the copy: {e}")
        name = f"MSFS controls {time.strftime('%Y-%m-%d')}{controls.COPY_EXT}"
        self._copy_filter(Gtk.FileDialog(title="Save a Copy of All Layouts", initial_name=name)).save(self, None, done)

    def open_controls_copy(self):
        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            self.show_controls_copy(path)
        self._copy_filter(Gtk.FileDialog(title="Compare with a Copy")).open(self, None, done)

    def show_controls_copy(self, path):
        try:
            CopyDialog(self, controls.open_copy(path)).present(self)
        except core.InstallError as e:
            self.toast(f"Couldn't open it: {e}")

    # ---------------- screenshot testing

    def controls_for_screenshot(self, what):
        if what.startswith("/"):
            return self.show_controls_copy(what)
        kind, _, file = what.partition(":")
        lay = next(x for x in self.layouts if x.file == file)
        {"show": LayoutDialog, "compare": CompareDialog,
         "note": lambda win, x: NoteDialog(win, x, self.control_notes.get(x.file))}[kind](self, lay).present(self)

    def throttle_for_screenshot(self, what):
        want, _, demo = what.partition("=")
        ThrottleDialog(self, self.throttle_setups[0], want, demo).present(self)

    def checkup_for_screenshot(self, what):
        want, _, test = what.partition("=")
        CheckupDialog(self, want, test).present(self)
