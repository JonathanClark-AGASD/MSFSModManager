"""Aircraft tab (mixin for Window)."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import aircraft  # noqa: E402
from . import batch  # noqa: E402
from . import core  # noqa: E402
from . import sorting  # noqa: E402
from .widgets import pill, plural  # noqa: E402


class AircraftTabMixin:
    # ---------------- aircraft page

    def _build_aircraft_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.aircraft_kind = "all"
        self.aircraft_menu = None
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        self.aircraft_status = Gtk.Label(hexpand=True, xalign=0)
        self.aircraft_status.add_css_class("dim-label")
        bar.append(self.aircraft_status)
        self.aircraft_status.set_valign(Gtk.Align.START)
        self.aircraft_status.set_margin_top(8)
        side, self.aircraft_search = self._search_side("Search aircraft", self._apply_aircraft_search)
        bar.append(self._list_tools("aircraft", self._fill_aircraft))
        bar.append(side)
        page.append(bar)
        self.aircraft_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                    margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
        page.append(Gtk.ScrolledWindow(child=Adw.Clamp(child=self.aircraft_box, maximum_size=1000), vexpand=True))
        outer, self.aircraft_menu_box = self._with_side_menu(page)
        return outer

    def _on_aircraft_menu(self, key):
        self.aircraft_kind = key
        self._apply_aircraft_search()

    def _fill_aircraft(self):
        while (child := self.aircraft_box.get_first_child()) is not None:
            self.aircraft_box.remove(child)
        mine = sorting.ordered(aircraft.installed_aircraft(self.packages, self.liveries),
                               self.sort_modes.get("aircraft"), lambda a: a.package.title,
                               lambda a: a.package.size, lambda a: self.dates.get(a.package.name, 0))
        stock = aircraft.default_aircraft() if core.community_path() else []
        local = sum(s.installed for s in stock)
        self.aircraft_status.set_label(f"{len(mine)} add-on · {len(stock)} stock"
                                       + (f" ({local} installed)" if local else ""))
        self._aircraft_rows = []
        self._reset_picks("aircraft")
        self.aircraft_menu = self._side_menu(self.aircraft_menu_box, [
            {"key": "all", "label": "All aircraft", "icon": "mlm-airplane-symbolic", "count": len(mine) + len(stock)},
            {"key": "addon", "label": "Your add-ons", "icon": "mlm-addon-symbolic", "count": len(mine)},
            {"key": "stock-installed", "label": "Downloaded", "icon": "mlm-drive-harddisk-symbolic", "count": local,
             "header": "Stock aircraft", "tooltip": "Stock aircraft fully downloaded to this PC"},
            {"key": "stock-streamed", "label": "Streamed", "icon": "mlm-airplane-symbolic", "count": len(stock) - local,
             "tooltip": "Stock aircraft that stream while you fly"},
        ], self.aircraft_kind, self._on_aircraft_menu)
        grp = Adw.PreferencesGroup(title="Your Add-on Aircraft",
                                   description="Aircraft installed in your Community folders.")
        if not mine:
            grp.add(Adw.ActionRow(title="No add-on aircraft yet",
                                  subtitle="Use Install… for a download, or the arrow next to it → Run Windows Installer… "
                                           "for aircraft that come as an installer"))
        for a in mine:
            extra = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
            if a.liveries:
                jump = Gtk.Button(label=plural(a.liveries), tooltip_text="Show this aircraft's liveries")
                jump.add_css_class("flat")
                jump.connect("clicked", lambda *_, a=a: self.show_liveries_for(a))
                extra.append(jump)
            if a.package.name == core.MADDOG_PKG:
                gear = Gtk.Button(icon_name="emblem-system-symbolic", valign=Gtk.Align.CENTER,
                                  tooltip_text="Maddog X settings (sound, lights, crew)")
                gear.add_css_class("flat")
                gear.connect("clicked", lambda *_: self.show_maddog_settings())
                extra.append(gear)
            row = self._addon_row(a.package, extra=extra, show_liveries=False)
            row.kind = "addon"
            used = self.controls_text(a.package.name)
            if used:
                row.set_subtitle_lines(2)
                row.set_subtitle(row.get_subtitle() + "\n" + GLib.markup_escape_text(used))
            row.search_text = " ".join((a.package.title, a.package.creator, a.package.name)).lower()
            grp.add(row)
            self._aircraft_rows.append((grp, row))
            p = a.package
            self._pickable("aircraft", row, batch.Item(p.path, p.title, p.size, package=p))
        self.aircraft_box.append(grp)
        sgrp = Adw.PreferencesGroup(
            title=f"Stock Aircraft on This PC ({len(stock)})",
            description="MSFS 2024 streams its built-in aircraft. Installed ones are fully downloaded to this PC "
                        "(MSFS's Content Manager can download others); the rest stream while you fly. "
                        "They're managed by the sim and can't be changed here.")
        for s in stock:
            sub = f"{s.maker} · made for MSFS {s.sim}"
            if s.installed:
                sub += f" · {core.human_size(s.size)} on disk"
            row = Adw.ActionRow(title=GLib.markup_escape_text(s.name), subtitle=GLib.markup_escape_text(sub))
            icon = Gtk.Image(icon_name="mlm-airplane-symbolic", pixel_size=20)
            if not s.installed:
                icon.add_css_class("dim-label")
            row.add_prefix(icon)
            if s.installed:
                row.add_suffix(pill("Installed"))
            else:
                row.add_suffix(pill("Streamed", "builtin"))
            row.search_text = " ".join((s.name, s.maker, s.package_id)).lower()
            row.kind = "stock-installed" if s.installed else "stock-streamed"
            sgrp.add(row)
            self._aircraft_rows.append((sgrp, row))
        if not stock:
            sgrp.add(Adw.ActionRow(title="None found yet", subtitle="Fly a stock aircraft once and it appears here"))
        self.aircraft_box.append(sgrp)
        self._apply_aircraft_search()
        self._picks_filled("aircraft")

    def _apply_aircraft_search(self):
        q = self._query(self.aircraft_search)
        groups = {}
        kind = getattr(self, "aircraft_kind", "all")
        for grp, row in getattr(self, "_aircraft_rows", []):
            hit = (not q or q in row.search_text) and kind in ("all", getattr(row, "kind", ""))
            row.set_visible(hit)
            groups[grp] = groups.get(grp, False) or hit
        for grp, any_hit in groups.items():
            grp.set_visible(any_hit or (not q and kind == "all"))
        self._show_miss(self.aircraft_box, self.aircraft_search, bool(q) and not any(groups.values()),
                        "aircraft", kind != "all")
        self._rows_filtered("aircraft")

    def show_liveries_for(self, a):
        folders = {f.upper() for f in a.folders}
        name = next(((core.MADDOG_AIRCRAFT if lv.is_maddog else lv.aircraft) for lv in self.liveries
                     if lv.aircraft.upper() in folders), None)
        self.stack.set_visible_child_name("all")
        if name:
            self.select_livery_filter(name)
