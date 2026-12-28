"""Liveries tab (mixin for Window)."""
import os
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import batch  # noqa: E402
from . import convert  # noqa: E402
from . import core  # noqa: E402
from . import sorting  # noqa: E402
from . import names  # noqa: E402
try:
    from . import pictures  # needs GdkPixbuf, which the app has anyway
except Exception:  # pragma: no cover
    pictures = None
from .widgets import THUMBS, describe, new_pill, only2024_pill, pill, placeholder_picture, plural, set_picture_size  # noqa: E402
from .installdialog import InstallDialogConvert  # noqa: E402
from .dialogs import PictureDialog  # noqa: E402
from . import widgets  # noqa: E402


class LiveriesTabMixin:
    def _build_all_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.aircraft_filter = "all"
        self.livery_menu = None
        top = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        self.all_status = Gtk.Label(hexpand=True, xalign=0, valign=Gtk.Align.START, margin_top=8)
        self.all_status.add_css_class("dim-label")
        top.append(self.all_status)
        side, self.all_search = self._search_side("Search liveries", self._apply_all_search)
        top.append(self._list_tools("all", self._fill_all))
        top.append(side)
        page.append(top)
        self.all_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                               margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
        clamp = Adw.Clamp(child=self.all_box, maximum_size=960)
        page.append(Gtk.ScrolledWindow(child=clamp, vexpand=True))
        outer, self.livery_menu_box = self._with_side_menu(page)
        return outer

    def _fill_livery_menu(self, groups):
        if self.aircraft_filter != "all" and self.aircraft_filter not in groups:
            self.aircraft_filter = "all"
        entries = [{"key": "all", "label": "All liveries", "icon": "mlm-list-symbolic",
                    "count": sum(len(v) for v in groups.values())}]
        first = True
        for ac, items in groups.items():
            entries.append({"key": ac, "label": core.short_aircraft(ac), "tooltip": core.pretty_aircraft(ac),
                            "icon": "mlm-airplane-symbolic", "count": len(items),
                            "header": "Aircraft" if first else None})
            first = False
            if ac == core.MADDOG_AIRCRAFT:          # the Maddog's variants, under it
                for v in ("MD82", "MD83", "MD88"):
                    n = sum(1 for lv in items if lv.variant in ("", v))
                    entries.append({"key": f"{ac}|{v}", "label": core.VARIANT_LABEL[v], "count": n, "sub": True,
                                    "tooltip": f"Liveries that work on the {core.VARIANT_LABEL[v]}"})
        current = self.aircraft_filter + (f"|{self.variant}" if self.aircraft_filter == core.MADDOG_AIRCRAFT
                                          and self.variant != "all" else "")
        self.livery_menu = self._side_menu(self.livery_menu_box, entries, current, self._on_livery_menu)

    def _on_livery_menu(self, key):
        ac, _, variant = key.partition("|")
        self.aircraft_filter, self.variant = ac, variant or "all"
        self._apply_all_search()

    def select_livery_filter(self, key):
        """Show all liveries ("all"), one aircraft's, or a Maddog variant's ("<aircraft>|MD82")."""
        if not self._side_select(self.livery_menu, key):
            self._on_livery_menu(key)

    def _apply_all_search(self):
        q = self._query(self.all_search)
        maddog = self.aircraft_filter == core.MADDOG_AIRCRAFT
        def match(lv):
            return self._livery_hit(lv, q) and (not maddog or self._variant_match(lv))
        shown = [lv for lv in self.liveries if match(lv) and
                 self.aircraft_filter in ("all", core.MADDOG_AIRCRAFT if lv.is_maddog else lv.aircraft)]
        self.all_status.set_label(self._livery_total(shown) if shown else "")
        for grp in getattr(self, "_groups", []):
            hits = 0
            for row in grp.rows:
                if row.livery is None:              # a pack: shown when any of its liveries matches
                    pack_hit = bool(q) and q in row.package.title.lower()
                    shown = [r for r in row.children if pack_hit or match(r.livery)]
                    for r in row.children:
                        r.set_visible(r in shown)
                    hit = bool(shown)
                    if q and shown and not pack_hit:
                        row.set_expanded(True)
                else:
                    hit = match(row.livery)
                row.set_visible(hit)
                hits += hit
            grp.set_visible(hits > 0 and self.aircraft_filter in ("all", grp.aircraft))
        self._show_miss(self.all_box, self.all_search,
                        bool(q) and not any(g.get_visible() for g in getattr(self, "_groups", [])),
                        "liveries", self.aircraft_filter != "all")
        self._rows_filtered("all")

    def livery_size(self, lv):
        """Space a livery takes: its whole package when the package holds only it, else its own
        folder. Liveries that come with an aircraft count as part of the aircraft (None)."""
        if lv.builtin:
            return None
        key = lv.path
        if key not in self._livery_sizes:
            pkg = self._package_of(lv)
            if pkg is not None and pkg.liveries == 1 and pkg.size:
                self._livery_sizes[key] = pkg.size
            else:
                self._livery_sizes[key] = core.tree_size(lv.path)
        return self._livery_sizes[key]

    def _package_of(self, lv):
        """The add-on (Package) a livery is in: matched by folder, as Community and Community2024
        could both hold a package of the same name."""
        path = lv.pkg_path
        return next((p for p in self.packages if p.path == path), None)

    def _livery_total(self, items):
        total = sum(self.livery_size(lv) or 0 for lv in items)
        return plural(len(items)) + (f" · {core.human_size(total)}" if total else "")

    def _livery_text(self, lv):
        n = self.livery_size(lv)
        return describe(lv) + (f" · {core.human_size(n)}" if n else "")

    def _list_tools(self, page, refill):
        """Select with the sort order under it: stacked, so narrow windows still fit."""
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.START)
        col.append(self._select_toggle())
        col.append(self._sort_control(page, refill))
        return col

    def _sort_control(self, page, refill):
        """This tab's sort order, remembered in settings."""
        keys = [k for k, _ in sorting.MODES]
        drop = Gtk.DropDown.new_from_strings([label for _, label in sorting.MODES])
        drop.set_valign(Gtk.Align.START)
        drop.set_tooltip_text("Sort order")
        drop.update_property([Gtk.AccessibleProperty.LABEL], ["Sort order"])
        current = self.sort_modes.get(page)
        drop.set_selected(keys.index(current) if current in keys else 0)

        def changed(*_):
            self.sort_modes[page] = keys[drop.get_selected()]
            core.save_settings(sort={k: v for k, v in self.sort_modes.items() if v != "default"} or None)
            refill()
        drop.connect("notify::selected", changed)
        return drop

    def _search_side(self, placeholder, on_change, switch=True):
        """A search field with the picture-size switch under it, for the right of a tab's bar."""
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.END,
                      valign=Gtk.Align.START)
        entry = Gtk.SearchEntry(placeholder_text=placeholder, width_chars=24)
        entry.connect("search-changed", lambda *_: on_change())
        col.append(entry)
        if switch:
            sw = self._picture_size_switch()
            sw.set_halign(Gtk.Align.END)
            col.append(sw)
        return col, entry

    def _show_miss(self, box, entry, miss, what, narrowed):
        """Say so when a search finds nothing, in place of the empty list in box. narrowed: the side
        menu limits what is searched."""
        scroller = box.get_ancestor(Gtk.ScrolledWindow)
        page = getattr(box, "miss_page", None)
        if page is None:
            page = box.miss_page = Adw.StatusPage(icon_name="edit-find-symbolic", title="Nothing found",
                                                  vexpand=True)
            clear = Gtk.Button(label="Clear Search", halign=Gtk.Align.CENTER)
            clear.add_css_class("pill")
            clear.connect("clicked", lambda *_: entry.set_text(""))
            page.set_child(clear)
            scroller.get_parent().insert_child_after(page, scroller)
        if miss:
            text = f"No {what} match “{entry.get_text().strip()}”."
            if narrowed:
                text += " Only the entry picked in the side menu was searched."
            page.set_description(GLib.markup_escape_text(text))
        page.set_visible(miss)
        scroller.set_visible(not miss)

    @staticmethod
    def _query(entry):
        return entry.get_text().strip().lower()

    @staticmethod
    def _livery_hit(lv, q):
        return not q or any(q in (x or "").lower() for x in (
            lv.name, lv.registration, lv.airline, lv.package, core.pretty_aircraft(lv.aircraft)))

    def _picture_size_switch(self):
        """Small / Medium / Large pictures, the same setting as Menu → Picture Size."""
        box = Gtk.Box(spacing=8)
        lab = Gtk.Label(label="Pictures")
        lab.add_css_class("dim-label")
        lab.add_css_class("caption")
        box.append(lab)
        tg = Adw.ToggleGroup(tooltip_text="Picture size in the lists")
        for key, label in (("small", "Small"), ("medium", "Medium"), ("large", "Large")):
            tg.add(Adw.Toggle(name=key, label=label))
        tg.set_active_name(self.lookup_action("picture-size").get_state().get_string())
        tg.connect("notify::active-name", self._on_size_switch)
        self._size_switches = getattr(self, "_size_switches", []) + [tg]
        box.append(tg)
        return box

    def _on_size_switch(self, tg, *_):
        name = tg.get_active_name()
        current = self.lookup_action("picture-size").get_state().get_string()
        # only a click counts: the group also reports a choice while it's being set up
        if name and name != current and tg.get_mapped():
            self.activate_action("win.picture-size", GLib.Variant("s", name))

    def on_picture_size(self, act, value):
        if act.get_state().get_string() == value.get_string():
            return
        for tg in getattr(self, "_size_switches", []):
            if tg.get_active_name() != value.get_string():
                tg.set_active_name(value.get_string())
        act.set_state(value)
        set_picture_size(value.get_string())
        core.save_settings(picture_size=value.get_string())
        self._fill_all()
        self._fill_aircraft()
        self._fill_addons()

    def _study_conversions(self):
        """Which 2020-format liveries can be converted for an installed 2024-format aircraft, and
        which liveries came from a conversion (and can be reverted)."""
        try:
            self.convert_targets = convert.targets()
            self.converted = convert.records()
        except OSError:
            self.convert_targets, self.converted = [], {}
        self.convertible = {}
        for lv in self.liveries:
            if lv.legacy and not lv.builtin and lv.enabled:
                c = convert.check(os.path.join(lv.path, "aircraft.cfg"), self.convert_targets)
                if c.ok:
                    self.convertible[lv.path] = c
                    if not c.target.profile:     # list it with the aircraft it's for
                        lv.aircraft = c.target.folder

    def _variant_match(self, lv):
        return self.variant == "all" or lv.variant in ("", self.variant)

    def _fill_all(self):
        self._pkg_by_path = {p.path: p for p in self.packages}
        while (child := self.all_box.get_first_child()) is not None:
            self.all_box.remove(child)
        groups = core.group_by_aircraft(self.liveries)
        self._groups = []
        self._reset_picks("all")
        self._fill_livery_menu(groups)
        if not groups:
            self.all_box.append(Adw.StatusPage(icon_name="folder-download-symbolic", title="No liveries found",
                                               description="Drop a livery download here, or use Install…"))
            return
        for ac, items in groups.items():
            grp = Adw.PreferencesGroup(title=GLib.markup_escape_text(core.pretty_aircraft(ac)),
                                       description=self._livery_total(items))
            grp.rows = []
            packs = {}
            for lv in items:
                if not lv.builtin:
                    packs.setdefault(lv.pkg_path, []).append(lv)
            done, units = set(), []          # (name, size, date, livery, package, pack?)
            for lv in sorted(items, key=lambda x: (not x.builtin, x.name.lower())):
                pkg = self._pkg_by_path.get(lv.pkg_path)
                date = self.dates.get(lv.package, 0)
                if pkg is not None and len(packs.get(lv.pkg_path, ())) > 1:
                    if lv.pkg_path not in done:      # a pack: one row that opens to its liveries
                        done.add(lv.pkg_path)
                        units.append((pkg.title, pkg.size, date, lv, pkg, True))
                    continue
                units.append((lv.name, self.livery_size(lv), date, lv, pkg, False))
            mode = self.sort_modes.get("all")
            for _name, _size, _date, lv, pkg, is_pack in sorting.ordered(
                    units, mode, lambda u: u[0], lambda u: u[1], lambda u: u[2]):
                if is_pack:
                    lvs = sorted(packs[lv.pkg_path], key=lambda x: x.name.lower())
                    if mode == "size":
                        lvs = sorting.ordered(lvs, mode, lambda x: x.name, self.livery_size, None)
                    row = self._pack_row(pkg, lvs)
                else:
                    row = self._row(lv, pkg)
                    row.livery = lv
                    self._pick_livery(row, lv, pkg)
                grp.rows.append(row)
                grp.add(row)
            grp.aircraft = ac
            grp.set_visible(self.aircraft_filter in ("all", ac))
            self._groups.append(grp)
            self.all_box.append(grp)
        self._apply_all_search()
        self._picks_filled("all")

    def _pack_row(self, p, lvs):
        """A livery pack: switch, picture, rename and remove for the whole pack; opens to its liveries."""
        exp = Adw.ExpanderRow(title=GLib.markup_escape_text(p.title), title_lines=1, subtitle_lines=1,
                              subtitle=GLib.markup_escape_text(
                                  f"Pack of {plural(len(lvs))} · {core.human_size(p.size)}  —  {p.name}"))
        exp.livery, exp.package, exp.children = None, p, []
        # before the picture: an ExpanderRow puts prefixes in the order added
        self._pickable("all", exp, batch.Item(p.path, p.title, p.size, package=p))
        pic = placeholder_picture(widgets.ROW_THUMB_W, widgets.ROW_THUMB_H, "row-thumb")
        pic.set_valign(Gtk.Align.CENTER)
        pic.set_margin_top(6)
        pic.set_margin_bottom(6)
        THUMBS.get(p.thumbnail or lvs[0].thumbnail, widgets.ROW_THUMB_W, widgets.ROW_THUMB_H, pic)
        exp.add_prefix(Adw.Clamp(child=pic, maximum_size=widgets.ROW_THUMB_W, tightening_threshold=widgets.ROW_THUMB_W))
        suffixes = [new_pill()] if p.name in self.new_names else []
        suffixes += [only2024_pill()] if p.only2024 else []
        if p.enabled:
            pick = self._package_picture_action(p)
            if pick:
                pb = Gtk.Button(icon_name="mlm-insert-image-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text="Change the pack's picture (here and in the MSFS Content Manager)")
                pb.add_css_class("flat")
                pb.connect("clicked", lambda *_, f=pick[1]: f())
                suffixes.append(pb)
            rn = Gtk.Button(icon_name="mlm-document-edit-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Rename the pack (here and in the MSFS Content Manager)")
            rn.add_css_class("flat")
            rn.connect("clicked", lambda *_: self.rename(names.for_package(p)))
            suffixes.append(rn)
        back = self.go_back_button(p)
        if back:
            suffixes.append(back)
        suffixes.append(self._package_switch(p, f"the whole pack ({plural(len(lvs))})"))
        rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove the whole pack",
                        valign=Gtk.Align.CENTER)
        rm.add_css_class("flat")
        rm.connect("clicked", lambda *_: self.confirm_remove_addon(p))
        suffixes.append(rm)
        for w in reversed(suffixes):          # ExpanderRow packs suffixes from the right
            exp.add_suffix(w)
        if not p.enabled:
            exp.add_css_class("dim-label")
        for lv in lvs:
            r = self._row(lv)
            r.livery = lv
            exp.add_row(r)
            exp.children.append(r)
            self._pick_livery(r, lv, None, pack=p)
        return exp

    def _pick_livery(self, row, lv, pkg, pack=None):
        """Selectable when the row has a remove button: the same switch and removal as the row's."""
        if lv.builtin or (not lv.enabled and pkg is None):
            return
        if not lv.enabled:                  # its trash button removes the package
            item = batch.Item(lv.path, lv.name, pkg.size, package=pkg)
        else:
            item = batch.Item(lv.path, lv.name, self.livery_size(lv) or 0, package=pkg, livery=lv)
        self._pickable("all", row, item, parent=pack.path if pack else None)

    def _package_switch(self, p, what="its package"):
        sw = Gtk.Switch(active=p.enabled, valign=Gtk.Align.CENTER,
                        tooltip_text=f"Loaded by MSFS (switches {what})" if p.enabled
                        else f"Switched off: MSFS doesn't load it (switches {what})")
        sw.connect("state-set", lambda _s, state: self.on_toggle_addon(p, state))
        return sw

    def _row(self, lv, pkg=None):
        """A livery. With pkg (a package holding only this livery) it also gets the package's switch."""
        row = Adw.ActionRow(title=GLib.markup_escape_text(lv.name),
                            subtitle=GLib.markup_escape_text(f"{self._livery_text(lv)}  —  {lv.package}"),
                            subtitle_lines=1, title_lines=1)
        pic = placeholder_picture(widgets.ROW_THUMB_W, widgets.ROW_THUMB_H, "row-thumb")
        pic.set_valign(Gtk.Align.CENTER)
        pic.set_margin_top(6)
        pic.set_margin_bottom(6)
        THUMBS.get(lv.thumbnail, widgets.ROW_THUMB_W, widgets.ROW_THUMB_H, pic)
        row.add_prefix(Adw.Clamp(child=pic, maximum_size=widgets.ROW_THUMB_W, tightening_threshold=widgets.ROW_THUMB_W))
        if lv.only2024 and (pkg is not None or lv.builtin):   # a pack's liveries: the pack row has the tag
            row.add_suffix(only2024_pill())
        if pkg is not None and not lv.builtin and lv.package in self.new_names:
            row.add_suffix(new_pill())
        if lv.is_maddog and lv.variant:
            row.add_suffix(pill(core.VARIANT_LABEL[lv.variant]))
        if lv.legacy and not lv.builtin and (lv.is_maddog or lv.path in getattr(self, "convertible", {})):
            row.add_suffix(pill("2020 format", "legacy"))   # only where that keeps it from loading
        if lv.package in getattr(self, "converted", {}):
            row.add_suffix(pill("Converted", "converted"))
            rv = Gtk.Button(label="Revert to Original", valign=Gtk.Align.CENTER,
                            tooltip_text="Put the original 2020 version back")
            rv.add_css_class("flat")
            rv.connect("clicked", lambda *_: self.confirm_revert(lv))
            row.add_suffix(rv)
        if lv.path in getattr(self, "convertible", {}):
            cv = Gtk.Button(valign=Gtk.Align.CENTER, tooltip_text="; ".join(self.convertible[lv.path].notes))
            cbox = Gtk.Box(spacing=6)
            cbox.append(Gtk.Label(label="Convert"))
            cbox.append(pill("Beta", "beta"))
            cv.set_child(cbox)
            cv.connect("clicked", lambda *_: self.confirm_convert([lv]))
            row.add_suffix(cv)
        back = None if lv.builtin else self.go_back_button(pkg)
        if back:
            row.add_suffix(back)
        if lv.builtin:
            row.add_suffix(pill("Included", "builtin"))
        elif not lv.enabled:                        # switched off: switch it on to change it
            if pkg is not None:
                row.add_suffix(self._package_switch(pkg))
                btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove livery",
                                 valign=Gtk.Align.CENTER)
                btn.add_css_class("flat")
                btn.connect("clicked", lambda *_: self.confirm_remove_addon(pkg))
                row.add_suffix(btn)
            row.add_css_class("dim-label")
        else:
            if pictures:
                pbtn = Gtk.Button(icon_name="mlm-insert-image-symbolic", tooltip_text="Change picture",
                                  valign=Gtk.Align.CENTER)
                pbtn.add_css_class("flat")
                pbtn.connect("clicked", lambda *_: self.change_picture(lv))
                row.add_suffix(pbtn)
            rn = Gtk.Button(icon_name="mlm-document-edit-symbolic", tooltip_text="Rename",
                            valign=Gtk.Align.CENTER)
            rn.add_css_class("flat")
            rn.connect("clicked", lambda *_: self.rename(names.for_livery(lv)))
            row.add_suffix(rn)
            if pkg is not None:
                row.add_suffix(self._package_switch(pkg))
            btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove livery", valign=Gtk.Align.CENTER)
            btn.add_css_class("flat")
            btn.connect("clicked", lambda *_: self.confirm_remove(lv))
            row.add_suffix(btn)
        return row

    # ---------------- livery pictures

    def change_picture(self, lv):
        if pictures is None:
            return
        pkg = self._package_of(lv)
        if pkg is not None and pkg.liveries == 1:   # the package is just this livery: its picture too
            thumb = pictures.package_thumbnail(pkg)
            if thumb:
                lv.extra["package_thumb"] = thumb
        PictureDialog(self, lv).present(self)

    def change_aircraft_picture(self, pkg):
        if pictures is None:
            return
        subject = pictures.AircraftPicture(pkg, self.liveries)
        if not subject.targets:
            self.toast("This add-on has no picture files the app can change")
            return
        PictureDialog(self, subject).present(self)

    def rename(self, subject):
        if subject is None:
            self.toast("This can't be renamed")
            return
        if core.sim_running():
            self.toast("Close MSFS first, then rename")
            return
        where = {"livery": "Shown here and in the MSFS livery picker.",
                 "add-on": "Shown here and in the MSFS Content Manager."}[subject.what]
        original = subject.original
        body = where + (f"\n\nOriginal name: {original}" if original else "")
        dlg = Adw.AlertDialog(heading=f"Rename {subject.what}", body=body)
        entry = Gtk.Entry(text=subject.current, activates_default=True, width_chars=40)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        if original:
            dlg.add_response("restore", "Restore Original Name")
        dlg.add_response("rename", "Rename")
        dlg.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("rename")
        dlg.set_close_response("cancel")
        entry.connect("changed", lambda e: dlg.set_response_enabled(
            "rename", bool(names.clean(e.get_text())) and names.clean(e.get_text()) != subject.current))
        dlg.set_response_enabled("rename", False)

        def on_resp(_d, r):
            try:
                if r == "rename":
                    new = names.rename(subject, entry.get_text())
                    self.toast(f"Renamed to {new}")
                elif r == "restore":
                    self.toast(f"Back to {names.restore(subject)}")
                else:
                    return
            except (core.InstallError, OSError, ValueError) as e:
                self.toast(f"Couldn't rename: {e}")
            self.refresh()
        dlg.connect("response", on_resp)
        dlg.present(self)
        entry.grab_focus()
        entry.select_region(0, -1)

    def _package_picture_action(self, p):
        """(tooltip, callback) for an add-on's picture button, or None when there's nothing to change."""
        if pictures is None:
            return None
        if p.category == "Aircraft":
            return "Change the aircraft's picture (here and in MSFS)", lambda: self.change_aircraft_picture(p)
        own = [lv for lv in self.liveries if lv.pkg_path == p.path and not lv.builtin]
        if p.category == "Liveries" and len(own) == 1:
            return "Change the livery's picture (here and in MSFS)", lambda: self.change_picture(own[0])
        what = {"Scenery": "scenery", "Liveries": "livery pack"}.get(p.category, "add-on")
        return (f"Change the {what}'s picture (here and in the MSFS Content Manager)",
                lambda: self.change_aircraft_picture(p))

    # ---------------- Maddog X settings

    def show_maddog_settings(self):
        path = core.maddog_ini_path()
        if not os.path.isfile(path):
            self.toast("The Maddog X settings file wasn't found")
            return
        vals = core.read_ini_values(path)
        changes = {}
        dlg = Adw.PreferencesDialog(title="Maddog X Settings", search_enabled=True)
        page = Adw.PreferencesPage()
        note = Adw.PreferencesGroup(description="Changes are saved to the aircraft's own settings file "
                                                "(maddogx.ini) when you close this window, and apply the next "
                                                "time you load the Maddog. A copy of the original file is kept. "
                                                "A Maddog X update may reset these.")
        page.add(note)
        for title, items in core.MADDOG_SETTINGS:
            grp = Adw.PreferencesGroup(title=title)
            for sec, key, label, kind, extra in items:
                cur = vals.get((sec, key))
                if cur is None:
                    continue
                if kind in ("vol", "pct"):
                    try:
                        v = float(cur)
                    except ValueError:
                        continue
                    row = Adw.SpinRow.new_with_range(0, 100, 5)
                    row.set_title(label)
                    row.set_value(v)
                    row.connect("notify::value", lambda r, _p, k=(sec, key): changes.__setitem__(k, str(int(r.get_value()))))
                elif kind == "bool":
                    row = Adw.SwitchRow(title=label, active=cur.strip() not in ("0", ""))
                    row.connect("notify::active", lambda r, _p, k=(sec, key): changes.__setitem__(k, "1" if r.get_active() else "0"))
                else:
                    row = Adw.ComboRow(title=label, model=Gtk.StringList.new(extra))
                    try:
                        row.set_selected(min(int(cur), len(extra) - 1))
                    except ValueError:
                        pass
                    row.connect("notify::selected", lambda r, _p, k=(sec, key): changes.__setitem__(k, str(r.get_selected())))
                grp.add(row)
            page.add(grp)
        dlg.add(page)

        def on_closed(*_):
            if not changes:
                return
            if core.sim_running():
                self.toast("MSFS is running: close the sim and try again, so it doesn't overwrite your changes")
                return
            try:
                core.save_maddog_settings(changes)
                self.toast(f"Saved {len(changes)} Maddog X setting{'s' if len(changes) != 1 else ''}")
            except (core.InstallError, OSError) as e:
                self.toast(f"Couldn't save the Maddog X settings: {e}")
        dlg.connect("closed", on_closed)
        dlg.present(self)

    def confirm_convert(self, liveries):
        if core.sim_running():
            self.toast("Close MSFS first, then convert")
            return
        names = "\n".join(f"• {lv.name}" for lv in liveries[:8]) + ("\n…" if len(liveries) > 8 else "")
        notes = {n for lv in liveries for n in self.convertible[lv.path].notes[1:]}
        body = (f"{names}\n\nThe converter is in beta: check the result in the sim. The original 2020 "
                "versions are kept, so each one can be put back with Revert to Original."
                + ("\n\n" + "\n".join(sorted(notes)) if notes else ""))
        dlg = Adw.AlertDialog(heading=f"Convert {plural(len(liveries), 'livery', 'liveries')} to the "
                                      "MSFS 2024 format? (Beta)", body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("convert", "Convert")
        dlg.set_response_appearance("convert", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("convert")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "convert" and InstallDialogConvert(self, liveries).present(self))
        dlg.present(self)

    def confirm_revert(self, lv):
        rec = self.converted.get(lv.package)
        if not rec:
            return
        if core.sim_running():
            self.toast("Close MSFS first, then revert")
            return
        dlg = Adw.AlertDialog(
            heading=f"Revert {lv.name} to the original?",
            body=f"The converted livery ({lv.package}) goes to the trash, and the original 2020 version "
                 f"({rec['original']}, kept since {rec.get('converted', 'the conversion')}) goes back into "
                 f"{rec.get('folder') or 'Community'}. The 2020 version won't load in a 2024-format aircraft.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("revert", "Revert to Original")
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def on_resp(_d, r):
            if r != "revert":
                return
            try:
                convert.revert(lv.package)
                self.toast(f"{lv.name}: original 2020 version restored")
            except (core.InstallError, OSError) as e:
                self.toast(f"Couldn't revert: {e}")
            self.refresh()
        dlg.connect("response", on_resp)
        dlg.present(self)
