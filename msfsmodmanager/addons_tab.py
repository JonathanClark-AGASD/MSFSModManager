"""Add-ons tab: add-ons, side programs, Store, conflicts, health (mixin for Window)."""
from dataclasses import replace as dc_replace
from types import SimpleNamespace
import os
import subprocess
import threading
import traceback
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gio, Gtk  # noqa: E402

from . import airports  # noqa: E402
from . import batch  # noqa: E402
from . import companions  # noqa: E402
from . import core  # noqa: E402
from . import help as helpdoc  # noqa: E402
from . import installers  # noqa: E402
from . import runlog  # noqa: E402
from . import signature  # noqa: E402
from . import names  # noqa: E402
from . import sorting  # noqa: E402
from . import store  # noqa: E402
from .widgets import THUMBS, new_pill, only2024_pill, pill, placeholder_picture, plural  # noqa: E402
from .installdialog import ask_start_options  # noqa: E402
from .dialogs import AddProgramDialog, InstallerDialog, failure_dialog  # noqa: E402
from . import widgets  # noqa: E402


class AddonsTabMixin:
    # ---------------- Windows installers

    def run_installer(self):
        if core.sim_running():
            self.toast("Close MSFS first: installers change the sim's files")
            return
        dlg = Gtk.FileDialog(title="Choose a Windows installer", modal=True)
        f = Gtk.FileFilter(name="Windows installers (.exe, .msi, or a .zip containing one)")
        for pat in ("*.exe", "*.msi", "*.zip", "*.EXE", "*.MSI", "*.ZIP"):
            f.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        dlg.set_default_filter(f)
        dl = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if dl:
            dlg.set_initial_folder(Gio.File.new_for_path(dl))

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            if path:
                self._confirm_installer(path)
        dlg.open(self, None, done)

    def _confirm_installer(self, path):
        how = installers.runner()
        if not how[0]:
            dlg = Adw.AlertDialog(heading="Can't run installers yet", body=how[1])
            dlg.add_response("ok", "OK")
            dlg.add_response("help", "Open Help")
            dlg.connect("response", lambda _d, r: r == "help" and self.show_help(helpdoc.topic_for(how[1])))
            dlg.present(self)
            return
        label = {"protontricks": "protontricks", "protontricks-flatpak": "protontricks (Flatpak)",
                 "proton": "the sim's Proton build"}[how[0]]
        name = os.path.basename(path)
        body = (f"{name} will run inside Microsoft Flight Simulator 2024's own Windows setup (its Proton "
                f"prefix), using {label}. Its install lands where the sim expects it, as on Windows.\n\n"
                "Only run installers you trust. A program run this way can change anything in the sim's "
                "Windows setup, including other add-ons, and can usually reach your personal files too "
                "(Documents, Downloads and so on). The checks below look for known problems. "
                "They can't promise a program is harmless.")
        dlg = Adw.AlertDialog(heading=f"Run {name}?", body=body)
        dlg.set_extra_child(self._installer_checks(path))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("run", "Run Installer")
        dlg.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "run" and InstallerDialog(self, path, how).present(self))
        dlg.present(self)
        return dlg

    def _installer_checks(self, path):
        """The signature line of the confirmation, filled in from a worker thread so the window
        never waits."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        def line(text):
            lab = Gtk.Label(label=text, wrap=True, xalign=0, selectable=True, max_width_chars=60)
            box.append(lab)
            return lab
        zipped = path.lower().endswith(".zip")
        sig = line("Digital signature: not checked (the installer is inside a .zip)" if zipped
                   else "Digital signature: checking…")

        def show(lab, text, bad=False):
            lab.set_label(text)
            if bad:
                lab.add_css_class("error")
            return False

        def work():
            res = signature.check(path)
            GLib.idle_add(show, sig, res.text(), res.status == "altered")
        if not zipped:
            threading.Thread(target=work, daemon=True).start()
        return box

    def _build_addons_page(self):
        self.profile_btn = Gtk.MenuButton(label="Profiles", tooltip_text="Saved sets of add-ons to switch on and off together",
                                          always_show_arrow=True, margin_start=12, margin_end=12, margin_bottom=12)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer, self.addon_bar = self._with_side_menu(page, bottom=self.profile_btn)
        self.addon_list = None
        self.addon_filter = "all"
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        act = Gio.SimpleAction.new("apply-profile", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.apply_profile(v.get_string()))
        self.add_action(act)
        act = Gio.SimpleAction.new("delete-profile", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.delete_profile(v.get_string()))
        self.add_action(act)
        act = Gio.SimpleAction.new("save-profile", None)
        act.connect("activate", lambda *_: self.save_profile())
        self.add_action(act)
        self.addon_status = Gtk.Label(xalign=0, hexpand=True, valign=Gtk.Align.START, margin_top=8)
        self.addon_status.add_css_class("dim-label")
        bar.append(self.addon_status)
        side, self.addon_search = self._search_side("Search add-ons", self._apply_addon_filter)
        bar.append(self._list_tools("addons", self._fill_addons))
        bar.append(side)
        page.append(bar)
        self.conflict_banner = Adw.Banner(button_label="Show Conflicts")
        self.conflict_banner.connect("button-clicked", lambda *_: self._select_addon_cat("Conflicts"))
        page.append(self.conflict_banner)
        self.addon_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                 margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
        page.append(Gtk.ScrolledWindow(child=Adw.Clamp(child=self.addon_box, maximum_size=1000), vexpand=True))
        return outer

    def _fill_addons(self):
        while (child := self.addon_box.get_first_child()) is not None:
            self.addon_box.remove(child)
        # aircraft live on the Aircraft tab and liveries on the Liveries tab; a livery package the
        # Liveries tab can't show (no livery found in it) stays here
        with_liveries = {lv.package for lv in self.liveries}
        shown = [p for p in self.packages if p.category != "Aircraft"
                 and not (p.category == "Liveries" and p.name in with_liveries)]
        by_cat = {}
        for p in shown:
            by_cat.setdefault(p.category, []).append(p)
        try:
            self.store_items = store.store_addons()
        except Exception:   # the Store list is extra: never let it stop the tab
            self.store_items = []
        try:
            self.conflicts = airports.find_conflicts(self.packages, self.store_items)
        except Exception:   # the conflict check is extra too
            traceback.print_exc()
            self.conflicts = []
        self._conflict_paths = airports.conflicts_by_path(self.conflicts)
        self._conflict_store = {}
        for c in self.conflicts:
            for it in c.store:
                self._conflict_store.setdefault(it.id, []).append(c)
        try:
            self.programs, self.programs_error = companions.read(), ""
        except core.InstallError as e:
            self.programs, self.programs_error = [], str(e)
        self.linux_programs = companions.linux_programs()
        entries = [{"key": "all", "label": "All add-ons", "icon": "mlm-addon-symbolic", "count": len(shown)}]
        entries += [{"key": cat, "label": cat, "count": len(by_cat[cat]),
                     "icon": self.CATEGORY_ICONS.get(cat, "mlm-package-x-generic-symbolic")}
                    for cat in core.CATEGORY_ORDER if cat in by_cat]
        if self.conflicts:
            entries.append({"key": "Conflicts", "label": "Conflicts", "count": len(self.conflicts),
                            "icon": "mlm-dialog-warning-symbolic",
                            "tooltip": "Airports installed more than once"})
        entries.append({"key": "Programs", "label": "Side Programs", "count": len(self.programs) + len(self.linux_programs),
                        "icon": "mlm-application-x-executable-symbolic", "header": "With the sim"})
        if self.store_items:
            entries.append({"key": "Store", "label": "MSFS Store", "count": len(self.store_items),
                            "icon": "mlm-package-x-generic-symbolic"})
        entries.append({"key": "Health", "label": "Health Check", "icon": "mlm-health-symbolic",
                        "tooltip": "Look for the usual reasons an add-on doesn't show up in the sim"})
        if self.addon_filter not in {e["key"] for e in entries}:
            self.addon_filter = "all"
        self.addon_list = self._side_menu(self.addon_bar, entries, self.addon_filter, self._on_addon_cat)
        self._fill_profile_menu()
        on = sum(p.enabled for p in shown)
        off = len(shown) - on
        size_on = sum(p.size for p in shown if p.enabled)
        self.addon_status.set_label(f"{on} enabled ({core.human_size(size_on)})"
                                    + (f" · {off} disabled" if off else ""))
        self._addon_groups = []
        self._reset_picks("addons")
        for cat in core.CATEGORY_ORDER:
            if cat not in by_cat:
                continue
            grp = Adw.PreferencesGroup(title=GLib.markup_escape_text(cat))
            grp.category = cat
            grp.rows = []
            for p in sorting.ordered(sorted(by_cat[cat], key=lambda x: x.title.lower()),
                                     self.sort_modes.get("addons"), lambda p: p.title, lambda p: p.size,
                                     lambda p: self.dates.get(p.name, 0)):
                row = self._addon_row(p)
                grp.add(row)
                grp.rows.append(row)
                self._pickable("addons", row, batch.Item(p.path, p.title, p.size, package=p))
            self.addon_box.append(grp)
            self._addon_groups.append(grp)
        self._conflict_groups()
        self.addon_box.append(self._programs_group())
        if self.store_items:
            on = sum(i.enabled for i in self.store_items)
            grp = Adw.PreferencesGroup(
                title="From the MSFS Store",
                description=f"{len(self.store_items)} add-ons from the in-sim Marketplace, {on} switched on. "
                            "The sim manages these: switch them on or off, download or remove them in "
                            "its Content Manager.")
            grp.category = "Store"
            grp.rows = []
            for it in self.store_items:
                row = self._store_row(it)
                grp.add(row)
                grp.rows.append(row)
            self.addon_box.append(grp)
            self._addon_groups.append(grp)
        self._health_group()
        self._apply_addon_filter()
        self._picks_filled("addons")

    def _programs_group(self):
        n = len(self.programs) + len(self.linux_programs)
        desc = ("Programs MSFS starts when it starts, such as CabinSim, CrossCheck or an aircraft's helper "
                "app. Switch one off to keep it from starting; removing it only takes it off this list. Linux "
                "programs can be listed here too: switched on, they start when you use Launch MSFS.")
        if self.programs_error:
            desc = f"Couldn't read the list: {self.programs_error}"
        grp = Adw.PreferencesGroup(title="Side Programs", description=desc)
        add = Gtk.Button(valign=Gtk.Align.CENTER, tooltip_text="Add a program for MSFS to start with it",
                         child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Add Program…"))
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: AddProgramDialog(self).present(self))
        grp.set_header_suffix(add)
        grp.category = "Programs"
        grp.rows = []
        for i, prog in [*enumerate(self.programs), *((None, p) for p in self.linux_programs)]:
            where = prog.path + (f"  {prog.args}" if prog.args else "")
            if prog.linux:
                where = ("Starts with MSFS when you use Launch MSFS" if prog.with_msfs
                         else "MSFS can't start this itself") + f"\n{prog.path}"
            row = Adw.ActionRow(title=GLib.markup_escape_text(prog.name), title_lines=1,
                                subtitle_lines=2 if prog.linux else 1, subtitle=GLib.markup_escape_text(where))
            icon = Gtk.Image(icon_name="mlm-application-x-executable-symbolic", pixel_size=32,
                             width_request=widgets.ROW_THUMB_W, height_request=min(widgets.ROW_THUMB_H, 63),
                             margin_top=6, margin_bottom=6)
            icon.add_css_class("dim-label")
            row.add_prefix(icon)
            if prog.linux:
                row.add_suffix(pill("Linux", "beta"))
            if not prog.found:
                row.add_suffix(pill("Not found", "legacy"))
            go = Gtk.Button(valign=Gtk.Align.CENTER, sensitive=prog.found,
                            tooltip_text=f"Start {prog.name} now"
                                         + ("" if prog.linux else ", in the sim's Windows setup"),
                            child=Adw.ButtonContent(icon_name="mlm-system-run-symbolic", label="Launch"))
            go.connect("clicked", lambda b, prog=prog: self._launch_program(b, prog))
            row.add_suffix(go)
            edit = Gtk.Button(icon_name="mlm-document-edit-symbolic", valign=Gtk.Align.CENTER,
                              tooltip_text="Start options")
            edit.add_css_class("flat")
            on = prog.with_msfs if prog.linux else prog.enabled
            tip = "Starts with MSFS" if on else "Doesn't start with MSFS"
            if prog.linux:
                tip = "Start with MSFS (when you use Launch MSFS)"
            sw = Gtk.Switch(active=on, valign=Gtk.Align.CENTER, tooltip_text=tip)
            if prog.linux:      # no start options: invisible, so the buttons line up
                edit.set_opacity(0)
                edit.set_sensitive(False)
                edit.set_tooltip_text(None)
                sw.connect("state-set", lambda _s, state, prog=prog: self._program_change(
                    lambda: companions.set_with_msfs(prog.path, state), sim_list=False))
            else:
                edit.connect("clicked", lambda *_, prog=prog, i=i: self._edit_program(i, prog))
                sw.connect("state-set", lambda _s, state, i=i: self._program_change(
                    lambda: companions.set_enabled(i, state)))
            row.add_suffix(edit)
            row.add_suffix(sw)
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Take off the list (the program stays installed)")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda *_, prog=prog, i=i: self._confirm_remove_program(i, prog))
            row.add_suffix(rm)
            row.package = SimpleNamespace(title=prog.name, creator="", name=prog.path)
            if not prog.enabled:       # dim the icon and text only: the buttons still work
                row.add_css_class("program-off")
                icon.set_opacity(0.55)
            grp.add(row)
            grp.rows.append(row)
        if not n:
            empty = Adw.ActionRow(title="None yet", subtitle="Add Program… lists the programs installed in "
                                                             "the sim's Windows setup, or takes a Linux one")
            grp.add(empty)
            empty.package = SimpleNamespace(title="", creator="", name="")
            grp.rows.append(empty)
        self._addon_groups.append(grp)
        return grp

    def _edit_program(self, i, prog):
        exe = companions.to_linux(prog.path)
        ask_start_options(self, f"Start options for {prog.name}", "Save", prog.args,
                          companions.default_args(exe) if exe else "",
                          lambda args: self._program_change(lambda: companions.set_args(i, args),
                                                            f"Saved the start options for {prog.name}"))

    def _program_change(self, fn, done=None, sim_list=True):
        if sim_list and core.sim_running():
            self.toast("Close MSFS first: it only reads this list when it starts")
            GLib.idle_add(self._fill_addons)
            return True
        try:
            fn()
            if done:
                self.toast(done)
        except (core.InstallError, OSError, IndexError) as e:
            self.toast(f"Couldn't change the list: {e}")
        GLib.idle_add(self._fill_addons)
        return False

    def watch_start(self, name, proc, seconds=30):
        """Say why, if a side program ends with an error soon after it was started."""
        def work():
            try:
                code = proc.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                return                  # still running: it started
            if code:
                text = runlog.details(code, proc.output())
                GLib.idle_add(lambda: (failure_dialog(
                    self, f"{name} didn't start", f"{name} closed with an error right after starting.",
                    text), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def _launch_program(self, button, prog):
        try:
            self.watch_start(prog.name, companions.launch(prog))
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't start {prog.name}: {e}")
            return
        if prog.linux or core.sim_running():
            self.toast(f"Starting {prog.name}… (it can take a few seconds to appear)")
        else:
            self.toast(f"Starting {prog.name}… To connect to MSFS, launch it again once the sim is running")
        button.set_sensitive(False)                 # one click, one copy
        GLib.timeout_add_seconds(8, lambda: (button.set_sensitive(True), False)[1])

    def _confirm_remove_program(self, i, prog):
        dlg = Adw.AlertDialog(heading=f"Take {prog.name} off the list?",
                              body="MSFS won't start it any more. The program itself stays installed; "
                                   "you can add it back with Add Program….")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("remove", "Take Off List")
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_close_response("cancel")
        if prog.linux:
            dlg.set_body("The program itself stays where it is; you can add it back with Add Program….")
            dlg.connect("response", lambda _d, r: r == "remove" and self._program_change(
                lambda: companions.remove_linux(prog.path), f"Took {prog.name} off the list", False))
        else:
            dlg.connect("response", lambda _d, r: r == "remove" and self._program_change(
                lambda: companions.remove(i), f"{prog.name} won't start with MSFS"))
        dlg.present(self)

    def _store_row(self, it):
        if it.installed:
            where = f"downloaded, {core.human_size(it.size)}"
        elif it.streamed:
            where = "streamed while you fly" + (f", {core.human_size(it.size)} kept" if it.size > 1 << 20 else "")
        else:
            where = "not on this PC"
        bits = [b for b in (it.publisher, f"made for {it.made_for}" if it.made_for else "", where) if b]
        row = Adw.ActionRow(title=GLib.markup_escape_text(it.name), title_lines=1, subtitle_lines=1,
                            subtitle=GLib.markup_escape_text(" · ".join(bits) + f"  —  {it.id}"))
        kind = it.content_type.upper() or ("LIVERY" if "liver" in it.id else "")
        icon = Gtk.Image(icon_name=self.STORE_ICONS.get(kind, "mlm-package-x-generic-symbolic"), pixel_size=32,
                         width_request=widgets.ROW_THUMB_W, height_request=min(widgets.ROW_THUMB_H, 63), margin_top=6, margin_bottom=6)
        icon.add_css_class("dim-label")
        row.add_prefix(icon)
        if it.id in getattr(self, "_conflict_store", {}):
            row.add_suffix(self._conflict_tag(self._conflict_store[it.id]))
        row.add_suffix(pill("Store"))
        row.add_suffix(pill("On") if it.enabled else pill("Off", "builtin"))
        row.package = SimpleNamespace(title=it.name, creator=it.publisher, name=it.id)
        if not it.enabled:
            row.add_css_class("dim-label")
        return row

    def _addon_row(self, p, extra=None, show_liveries=True):
        version = p.version if len(p.version) <= 14 else p.version[:12] + "…"
        bits = [b for b in (p.creator[:40], f"v{version}" if version else "", core.human_size(p.size)) if b]
        if p.liveries and show_liveries:
            bits.append(plural(p.liveries))
        row = Adw.ActionRow(title=GLib.markup_escape_text(p.title),
                            subtitle=GLib.markup_escape_text(" · ".join(bits) + f"  —  {p.name}"),
                            subtitle_lines=1, title_lines=1)
        if p.thumbnail:
            pic = placeholder_picture(widgets.ROW_THUMB_W, widgets.ROW_THUMB_H, "row-thumb")
            pic.set_valign(Gtk.Align.CENTER)
            pic.set_margin_top(6)
            pic.set_margin_bottom(6)
            THUMBS.get(p.thumbnail, widgets.ROW_THUMB_W, widgets.ROW_THUMB_H, pic)
            row.add_prefix(Adw.Clamp(child=pic, maximum_size=widgets.ROW_THUMB_W, tightening_threshold=widgets.ROW_THUMB_W))
        else:
            icon = Gtk.Image(icon_name=self.CATEGORY_ICONS.get(p.category, "mlm-package-x-generic-symbolic"),
                             pixel_size=32, width_request=widgets.ROW_THUMB_W, height_request=widgets.ROW_THUMB_H,
                             margin_top=6, margin_bottom=6)
            icon.add_css_class("dim-label")
            row.add_prefix(icon)
        if p.name in self.new_names:
            row.add_suffix(new_pill())
        if p.only2024:
            row.add_suffix(only2024_pill())
        if not p.enabled:
            row.add_suffix(pill("Disabled", "builtin"))
        if p.path in getattr(self, "_conflict_paths", {}):
            row.add_suffix(self._conflict_tag(self._conflict_paths[p.path], p))
        if extra is not None:
            row.add_suffix(extra)
        back = self.go_back_button(p)
        if back:
            row.add_suffix(back)
        pick = self._package_picture_action(p)
        if pick:
            pbtn = Gtk.Button(icon_name="mlm-insert-image-symbolic", tooltip_text=pick[0], valign=Gtk.Align.CENTER)
            pbtn.add_css_class("flat")
            pbtn.connect("clicked", lambda *_, f=pick[1]: f())
            row.add_suffix(pbtn)
        rn = Gtk.Button(icon_name="mlm-document-edit-symbolic", tooltip_text="Rename", valign=Gtk.Align.CENTER)
        rn.add_css_class("flat")
        rn.connect("clicked", lambda *_: self.rename(names.for_package(p)))
        row.add_suffix(rn)
        sw = Gtk.Switch(active=p.enabled, valign=Gtk.Align.CENTER,
                        tooltip_text="Loaded by MSFS" if p.enabled else "Not loaded by MSFS")
        sw.connect("state-set", lambda _s, state, p=p: self.on_toggle_addon(p, state))
        row.add_suffix(sw)
        btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove add-on", valign=Gtk.Align.CENTER)
        btn.add_css_class("flat")
        btn.connect("clicked", lambda *_: self.confirm_remove_addon(p))
        row.add_suffix(btn)
        row.package = p
        if not p.enabled:
            row.add_css_class("dim-label")
        return row

    def _on_addon_cat(self, key):
        self.addon_filter = key
        self._apply_addon_filter()

    def _select_addon_cat(self, name):
        if not self._side_select(self.addon_list, name):
            self._on_addon_cat(name)

    def _apply_addon_filter(self):
        q = self.addon_search.get_text().strip().lower()
        for grp in getattr(self, "_addon_groups", []):
            any_visible = False
            for row in grp.rows:
                p = row.package
                hit = not q or q in p.title.lower() or q in p.creator.lower() or q in p.name.lower()
                row.set_visible(hit)
                any_visible |= hit
            if not grp.rows:            # a heading-only group (the Conflicts intro)
                any_visible = True
            shown_in = (grp.category,) if grp.category in ("Conflicts", "Health") else ("all", grp.category)
            grp.set_visible(any_visible and self.addon_filter in shown_in)
        self._show_miss(self.addon_box, self.addon_search,
                        bool(q) and not any(g.get_visible() for g in getattr(self, "_addon_groups", [])),
                        "add-ons", self.addon_filter != "all")
        banner = getattr(self, "conflict_banner", None)
        if banner is not None:
            n = len(getattr(self, "conflicts", []))
            if n == 1:
                c = self.conflicts[0]
                banner.set_title(f"{c.icao} is installed more than once. Duplicate airports cause scenery "
                                 "and GSX problems")
            elif n:
                banner.set_title(f"{n} airports are installed more than once. Duplicate airports cause "
                                 "scenery and GSX problems")
            banner.set_revealed(bool(n) and self.addon_filter != "Conflicts")
        self._rows_filtered("addons")

    # ---------------- scenery conflicts (duplicate airports)

    @staticmethod
    def _airport_label(c):
        return c.icao + (f" · {c.name}" if c.name and c.name.upper() != c.icao else "")

    def _conflict_tag(self, conflicts, p=None):
        """A warning tag for a row whose airport another enabled add-on also has. Opens Conflicts."""
        icaos = ", ".join(c.icao for c in conflicts[:3]) + ("…" if len(conflicts) > 3 else "")
        others = []
        for c in conflicts:
            others += [q.title for q in c.packages if q is not p] + [f"{it.name} (MSFS Store)" for it in c.store]
        box = Gtk.Box(spacing=4)
        box.add_css_class("tag")
        box.add_css_class("legacy")
        box.append(Gtk.Image(icon_name="mlm-dialog-warning-symbolic", pixel_size=12))
        box.append(Gtk.Label(label=f"Duplicate {icaos}"))
        btn = Gtk.Button(child=box, valign=Gtk.Align.CENTER,
                         tooltip_text="Also installed: " + "; ".join(dict.fromkeys(others))
                                      + ". Click to choose which one to keep.")
        btn.add_css_class("flat")
        btn.add_css_class("conflict-tag")
        btn.connect("clicked", lambda *_: self._select_addon_cat("Conflicts"))
        return btn

    def _conflict_groups(self):
        if not self.conflicts:
            return
        intro = Adw.PreferencesGroup(
            title="Duplicate airports",
            description="These airports come from more than one add-on. MSFS loads them all, and the copies "
                        "fight over the same ground: missing or doubled buildings, floating or sunken "
                        "taxiways, and GSX working on the wrong layout. Keep one copy of each airport on. "
                        "Keep This One switches the others off; switch them back on any time under Scenery.")
        intro.category, intro.rows = "Conflicts", []
        self.addon_box.append(intro)
        self._addon_groups.append(intro)
        for c in self.conflicts:
            n = len(c.packages)
            where = (f"In {n} add-ons in your Community folders" if not c.store else
                     "In your Community folder" + (f" ({n} add-ons)" if n > 1 else "") + " and from the MSFS Store")
            grp = Adw.PreferencesGroup(title=GLib.markup_escape_text(self._airport_label(c)),
                                       description=GLib.markup_escape_text(where))
            grp.category, grp.rows = "Conflicts", []
            for p in c.packages:
                folder = core.COMMUNITY2024 if p.only2024 else "Community"
                bits = [b for b in (p.creator[:40], f"v{p.version}" if p.version else "", folder) if b]
                row = Adw.ActionRow(title=GLib.markup_escape_text(p.title), title_lines=1, subtitle_lines=1,
                                    subtitle=GLib.markup_escape_text(" · ".join(bits) + f"  —  {p.name}"))
                icon = Gtk.Image(icon_name=self.CATEGORY_ICONS["Scenery"], pixel_size=24, margin_start=6)
                icon.add_css_class("dim-label")
                row.add_prefix(icon)
                if p.only2024:
                    row.add_suffix(only2024_pill())
                row.add_suffix(self._keep_button(c, p, f"Keep {p.title} and switch the other copies off"))
                row.package = p
                grp.add(row)
                grp.rows.append(row)
            for it in c.store:
                row = Adw.ActionRow(title=GLib.markup_escape_text(it.name), title_lines=1, subtitle_lines=1,
                                    subtitle=GLib.markup_escape_text(
                                        " · ".join(b for b in (it.publisher, "managed by the sim") if b)
                                        + f"  —  {it.id}"))
                icon = Gtk.Image(icon_name=self.CATEGORY_ICONS["Scenery"], pixel_size=24, margin_start=6)
                icon.add_css_class("dim-label")
                row.add_prefix(icon)
                row.add_suffix(pill("Store"))
                row.add_suffix(self._keep_button(c, it, "Keep the MSFS Store copy and switch the Community "
                                                        "copies off"))
                row.package = SimpleNamespace(title=it.name, creator=it.publisher, name=it.id)
                grp.add(row)
                grp.rows.append(row)
            self.addon_box.append(grp)
            self._addon_groups.append(grp)

    def _keep_button(self, conflict, keep, tip):
        btn = Gtk.Button(label="Keep This One", valign=Gtk.Align.CENTER, tooltip_text=tip)
        btn.connect("clicked", lambda *_: self.keep_airport(conflict, keep))
        return btn

    def keep_airport(self, conflict, keep):
        """Keep one copy of a duplicated airport: switch the other Community copies off with the
        normal on/off move (so profiles see it), with Undo. Store copies are the sim's to switch."""
        switched, failed = [], []
        for p in conflict.packages:
            if p is keep:
                continue
            try:
                switched.append(dc_replace(p, path=core.set_enabled(p, False), enabled=False))
            except (core.InstallError, OSError) as e:
                failed.append(f"{p.title}: {e}")
        kept = keep.name if keep in conflict.store else keep.title
        if failed:
            self.toast("Couldn't switch off " + "; ".join(failed))
        if switched:
            msg = f"Kept {kept} for {conflict.icao}, switched off " + ", ".join(p.title for p in switched)
            if keep not in conflict.store and conflict.store:
                msg += ". The MSFS Store copy is still on: switch it off in the sim's Content Manager"
            elif core.sim_running():
                msg += ". Restart MSFS to apply"
            t = Adw.Toast(title=GLib.markup_escape_text(msg), button_label="Undo", timeout=10)

            def on_undo(*_):
                for p in switched:
                    try:
                        core.set_enabled(p, True)
                    except (core.InstallError, OSError) as e:
                        self.toast(f"Couldn't switch {p.title} back on: {e}")
                self.refresh()
            t.connect("button-clicked", on_undo)
            self.toasts.add_toast(t)
        elif not failed and conflict.store:
            store_names = ", ".join(it.name for it in conflict.store)
            self.toast(f"To keep {kept}, switch {store_names} off in the sim's Content Manager: "
                       "the app can't switch MSFS Store items")
        GLib.idle_add(lambda: (self.refresh(), False)[1])

    def on_toggle_addon(self, p, state):
        if state == p.enabled:
            return False
        try:
            core.set_enabled(p, state)
            msg = f"{'Enabled' if state else 'Disabled'} {p.title}"
            if core.sim_running():
                msg += ". Restart MSFS to apply"
            self.toast(msg)
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't change {p.title}: {e}")
        GLib.idle_add(lambda: (self.refresh(), False)[1])
        return False

    def confirm_remove_addon(self, p):
        body = (f"{p.name} ({core.human_size(p.size)})")
        if p.category == "Aircraft":
            body = "This removes the aircraft itself: " + body + \
                   ". To stop loading it without removing it, switch it off instead."
        if p.name in self.previous:
            body += "\n\nIts kept previous version stays, under Storage."
        self._confirm_removal(f"Remove {p.title}?", body, lambda: core.remove_package(p))

    def _health_group(self):
        """Add-ons ▸ Health Check. The checks only read; they run in the background whenever the
        page comes into view (and again after each fix, since fixing refreshes the window)."""
        grp = Adw.PreferencesGroup(
            title="Health Check",
            description="Looks through Community and Community2024 for the usual reasons an add-on doesn't "
                        "show up in the sim. Nothing changes until you press a fix, and fixes work only "
                        "while MSFS is closed.")
        again = Gtk.Button(label="Check Again", valign=Gtk.Align.CENTER)
        again.add_css_class("flat")
        grp.set_header_suffix(again)
        grp.category, grp.rows, grp.shown, grp.checked = "Health", [], [], False
        again.connect("clicked", lambda *_: self._run_health(grp))
        grp.connect("map", lambda *_: grp.checked or self._run_health(grp))
        self.addon_box.append(grp)
        self._addon_groups.append(grp)
        return grp

    def _health_rows(self, grp, rows):
        for r in grp.shown:
            grp.remove(r)
        grp.shown = rows
        for r in rows:
            grp.add(r)

    def _run_health(self, grp):
        grp.checked = True
        spin = Adw.Spinner(width_request=32, height_request=32)
        row = Adw.ActionRow(title="Checking…")
        row.add_prefix(spin)
        self._health_rows(grp, [row])
        keep = [held for r in self.pending_removals for held, _ in r.items]

        def work():
            from . import health
            try:
                problems, error = health.check(keep=keep), ""
            except Exception as e:   # a check that trips over an odd folder mustn't break the page
                traceback.print_exc()
                problems, error = [], str(e)
            GLib.idle_add(self._show_health, grp, problems, error)
        threading.Thread(target=work, daemon=True).start()

    def _show_health(self, grp, problems, error):
        if grp.get_root() is None:      # the page was rebuilt meanwhile
            return False
        if error or not core.community_path():
            row = Adw.ActionRow(title="Couldn't check" if error else "No Community folder set",
                                subtitle=GLib.markup_escape_text(error or "Choose it in Preferences first."))
            self._health_rows(grp, [row])
            return False
        if not problems:
            row = Adw.ActionRow(title="All good", subtitle="Nothing found that would keep an add-on "
                                                           "from showing up in the sim.")
            icon = Gtk.Image(icon_name="mlm-health-symbolic", pixel_size=24, margin_start=4, margin_end=4)
            icon.add_css_class("success")
            row.add_prefix(icon)
            self._health_rows(grp, [row])
            return False
        rows = []
        for p in problems:
            row = Adw.ActionRow(title=GLib.markup_escape_text(p.title), subtitle=GLib.markup_escape_text(p.detail))
            icon = Gtk.Image(icon_name=self.HEALTH_ICONS.get(p.kind, "mlm-dialog-warning-symbolic"),
                             pixel_size=24, margin_start=4, margin_end=4)
            icon.add_css_class("warning")
            row.add_prefix(icon)
            if p.fix_label:
                btn = Gtk.Button(label=p.fix_label, valign=Gtk.Align.CENTER)
                btn.connect("clicked", lambda _b, p=p: self._health_fix(p))
                row.add_suffix(btn)
            rows.append(row)
        self._health_rows(grp, rows)
        return False

    def _health_fix(self, p):
        if core.sim_running():
            self.toast("Close MSFS first, then fix")
            return
        if p.kind in ("empty", "not-package"):        # the usual removal: Undo, then the trash
            if p.confirm:
                where = os.path.basename(os.path.dirname(p.paths[0]))
                self._confirm_removal(f"Remove {p.packages[0]}?",
                                      f"{where}/{p.packages[0]} ({core.human_size(core.tree_size(p.paths[0]))}) "
                                      "has no manifest.json, so the sim doesn't load it.", p.fix)
            else:
                self._remove(p.fix, permanent=False)
            return
        try:
            undo = p.fix()
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't fix it: {e}")
            self.refresh()
            return
        msg = {"nested": f"Moved {', '.join(p.packages)} into place",
               "layout": f"Rebuilt the file list of {p.packages[0]}",
               "replaces": f"Switched off {p.packages[0]}",
               "aircraft-off": f"Switched on {p.packages[-1]}",
               "leftovers": "Moved the leftover work files to the trash"}.get(p.kind, "Fixed")
        self.refresh()
        t = Adw.Toast(title=GLib.markup_escape_text(msg), timeout=10)
        if callable(undo):
            t.set_button_label("Undo")

            def on_undo(*_):
                if core.sim_running():
                    self.toast("Close MSFS first, then undo")
                    return
                try:
                    undo()
                    self.toast("Undone")
                except (core.InstallError, OSError) as e:
                    self.toast(f"Couldn't undo: {e}")
                self.refresh()
            t.connect("button-clicked", on_undo)
        self.toasts.add_toast(t)
