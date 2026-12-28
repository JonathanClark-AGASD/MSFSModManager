"""Storage tab (mixin for Window)."""
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gtk, PangoCairo  # noqa: E402

from . import core  # noqa: E402
from . import storage  # noqa: E402
from .widgets import _ink_on, _rounded, only2024_pill, storage_rgb  # noqa: E402


class StorageTabMixin:
    # ---------------- storage page

    def _build_storage_page(self):
        self.storage_report = None
        self.storage_filter = "all"
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_top=18, margin_bottom=24, margin_start=12, margin_end=12)
        # headline numbers
        top = Gtk.Box(spacing=36)
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        cap = Gtk.Label(label="Flight Simulator on this PC", xalign=0)
        cap.add_css_class("dim-label")
        hero.append(cap)
        self.storage_total = Gtk.Label(label="…", xalign=0)
        self.storage_total.add_css_class("storage-hero")
        hero.append(self.storage_total)
        top.append(hero)
        self.storage_stats = Gtk.Box(spacing=36, valign=Gtk.Align.END, margin_bottom=8)
        top.append(self.storage_stats)
        box.append(top)
        # one bar, split by kind
        self.storage_bar = Gtk.DrawingArea(content_height=28, hexpand=True, has_tooltip=True)
        self.storage_bar.set_draw_func(self._draw_storage_bar)
        self.storage_bar.connect("query-tooltip", self._storage_bar_tip)
        box.append(self.storage_bar)
        self.cache_button = Gtk.Button(halign=Gtk.Align.END, visible=False)
        self.cache_button.connect("clicked", lambda *_: self.confirm_clear_cache())
        self.previous_button = Gtk.Button(visible=False, tooltip_text="Go back to one, or remove them to free the space")
        self.previous_button.connect("clicked", lambda *_: self.show_previous())
        self.cache_button.set_halign(Gtk.Align.FILL)
        tidy = Gtk.Box(spacing=12, halign=Gtk.Align.END)
        tidy.append(self.previous_button)
        tidy.append(self.cache_button)
        box.append(tidy)
        # every item, biggest first (the side menu is the bar's key and the filter)
        frow = Gtk.Box(spacing=12, margin_top=12)
        self.storage_shown = Gtk.Label(xalign=0, hexpand=True, valign=Gtk.Align.START, margin_top=8)
        self.storage_shown.add_css_class("heading")
        frow.append(self.storage_shown)
        side, self.storage_search = self._search_side("Search items", self._apply_storage_search, switch=False)
        frow.append(side)
        box.append(frow)
        self.storage_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.storage_list.add_css_class("boxed-list")
        self.storage_list.set_filter_func(self._storage_row_visible)
        box.append(self.storage_list)
        self.storage_miss = Gtk.Label(wrap=True, visible=False, margin_top=24, margin_bottom=24)
        self.storage_miss.add_css_class("dim-label")
        box.append(self.storage_miss)
        note = Gtk.Label(xalign=0, wrap=True, label=(
            "Add-on sizes come from each package's file list. The rolling cache and other sim content are "
            "managed by the sim: change the cache size in MSFS's settings, and remove content with its "
            "Content Manager. The rolling cache can also be cleared here while MSFS is closed."))
        note.add_css_class("dim-label")
        note.add_css_class("caption")
        box.append(note)
        self.storage_menu = None
        outer, self.storage_menu_box = self._with_side_menu(
            Gtk.ScrolledWindow(child=Adw.Clamp(child=box, maximum_size=1000), vexpand=True))
        return outer

    def _scan_storage(self):
        if not core.community_path():
            return
        packages = list(self.packages)

        def work():
            try:
                rep = storage.scan(packages)
            except OSError:
                return
            GLib.idle_add(lambda: (setattr(self, "storage_report", rep), self._fill_storage(), False)[2])
        threading.Thread(target=work, daemon=True).start()

    def _fill_storage(self):
        rep = self.storage_report
        if rep is None:
            return
        total = rep.total or 1
        self.storage_total.set_label(core.human_size(rep.total))
        while (c := self.storage_stats.get_first_child()) is not None:
            self.storage_stats.remove(c)
        addons = sum(i.size for i in rep.items if i.category in ("aircraft", "liveries", "addons"))
        stats = [("Your add-ons", core.human_size(addons))]
        if rep.drive:
            stats.append(("Free on this drive", f"{core.human_size(rep.free)} of {core.human_size(rep.drive)}"))
        for label, value in stats:
            b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            lab = Gtk.Label(label=label, xalign=0)
            lab.add_css_class("dim-label")
            b.append(lab)
            val = Gtk.Label(label=value, xalign=0)
            val.add_css_class("storage-stat")
            b.append(val)
            self.storage_stats.append(b)
        # legend, in the bar's order
        parts = rep.by_category()
        self.storage_bar.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["Storage by kind: " + ", ".join(f"{l} {core.human_size(n)} ({n / total:.0%})" for _, l, n in parts)])
        self.storage_bar.queue_draw()
        if self.storage_filter != "all" and self.storage_filter not in {k for k, _l, _n in parts}:
            self.storage_filter = "all"
        entries = [{"key": "all", "label": "Everything", "icon": "mlm-drive-harddisk-symbolic",
                    "count": core.human_size(rep.total)}]
        entries += [{"key": k, "label": label, "swatch": k, "count": core.human_size(n),
                     "header": "By kind" if idx == 0 else None,
                     "tooltip": f"{label}: {core.human_size(n)} ({n / total:.0%})"}
                    for idx, (k, label, n) in enumerate(parts)]
        self.storage_menu = self._side_menu(self.storage_menu_box, entries, self.storage_filter,
                                            self._on_storage_filter)
        self._storage_heading()
        # the list
        self.storage_list.remove_all()
        for item in rep.items:
            self.storage_list.append(self._storage_row(item, total))
        self._storage_scale()
        self._update_cache_button()
        self.previous_button.set_visible(bool(self.previous))
        self.previous_button.set_label(
            f"Previous Versions ({core.human_size(sum(c.size for c in self.previous.values()))})…")

    def _update_cache_button(self, running=None):
        cache = self.storage_report.cache if self.storage_report else None
        self.cache_button.set_visible(bool(cache and cache[1]))
        if not cache:
            return
        running = core.sim_running() if running is None else running
        busy = running or bool(self.launching)
        self.cache_button.set_label(f"Clear Rolling Cache ({core.human_size(cache[1])})…")
        self.cache_button.set_sensitive(not busy)
        self.cache_button.set_tooltip_text("Close MSFS first" if busy else "Delete the file to free the space")

    def confirm_clear_cache(self):
        cache = self.storage_report.cache if self.storage_report else None
        if not cache:
            return
        if core.sim_running() or self.launching:
            self.toast("Close MSFS first")
            self._update_cache_button(True)
            return
        path, size = cache
        dlg = Adw.AlertDialog(heading="Clear the rolling cache?", body=(
            f"This deletes {storage.ROLLING_CACHE} and frees {core.human_size(size)}. MSFS makes it again, "
            "and will stream more at first while you fly. Your add-ons and settings aren't touched.\n\n"
            "This can't be undone: the file is deleted, not moved to the trash."))
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("clear", "Clear Cache")
        dlg.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "clear" and self._clear_cache(path))
        dlg.present(self)

    def _clear_cache(self, path):
        try:
            if self.launching:
                raise core.InstallError("close MSFS first")
            freed = storage.clear_rolling_cache(path)
        except core.InstallError as e:
            self.toast(f"Not cleared: {e}")
        else:
            self.toast(f"Rolling cache cleared: {core.human_size(freed)} freed")
        self._scan_storage()

    def _storage_row_visible(self, row):
        item = row.item
        q = self._query(self.storage_search)
        return (self.storage_filter == "all" or item.category == self.storage_filter) and (
            not q or any(q in x.lower() for x in (item.name, item.detail, storage.CATEGORY_NAMES[item.category])))

    def _apply_storage_search(self):
        self.storage_list.invalidate_filter()
        if self.storage_report:
            self._storage_scale()

    def _on_storage_filter(self, key):
        self.storage_filter = key
        self._storage_heading()
        self.storage_list.invalidate_filter()
        if self.storage_report:
            self._storage_scale()

    def _storage_heading(self):
        label = "Everything" if self.storage_filter == "all" else storage.CATEGORY_NAMES.get(self.storage_filter, "")
        self.storage_shown.set_label(f"{label}, biggest first")

    def _storage_scale(self):
        """Bars are scaled to the biggest item shown."""
        rep = self.storage_report
        shown = [i.size for i in rep.items if self._storage_row_visible(type("R", (), {"item": i}))]
        self._storage_max = max(shown or [1]) or 1
        q = self.storage_search.get_text().strip()
        self.storage_miss.set_label(f"Nothing found: no items match “{q}”." + (
            " Only the entry picked in the side menu was searched." if self.storage_filter != "all" else ""))
        self.storage_miss.set_visible(bool(q) and not shown)
        self.storage_list.set_visible(bool(shown))
        row = self.storage_list.get_first_child()
        while row is not None:
            row.bar.queue_draw()
            row = row.get_next_sibling()

    def _storage_row(self, item, total):
        kind = storage.CATEGORY_NAMES[item.category]
        row = Adw.ActionRow(title=GLib.markup_escape_text(item.name), title_lines=1, subtitle_lines=1,
                            subtitle=GLib.markup_escape_text(" · ".join(x for x in (kind, item.detail) if x)))
        row.item = item
        dot = Gtk.DrawingArea(content_width=10, content_height=10, valign=Gtk.Align.CENTER)
        dot.set_draw_func(lambda _a, cr, w, h: (cr.set_source_rgb(*storage_rgb(item.category)),
                                                cr.arc(w / 2, h / 2, w / 2, 0, 6.2832), cr.fill()))
        row.add_prefix(dot)
        if item.only2024:
            row.add_suffix(only2024_pill())
        bar = Gtk.DrawingArea(content_width=220, content_height=8, valign=Gtk.Align.CENTER)

        def draw(_a, cr, w, h):
            frac = item.size / getattr(self, "_storage_max", 1)
            bw = max(h, w * min(frac, 1)) if item.size else 0
            if bw:
                cr.set_source_rgb(*storage_rgb(item.category))
                _rounded(cr, 0, 0, bw, h, h / 2)
                cr.fill()
        bar.set_draw_func(draw)
        row.bar = bar
        row.add_suffix(bar)
        size = Gtk.Label(label=core.human_size(item.size), width_chars=9, xalign=1)
        size.add_css_class("size-col")
        row.add_suffix(size)
        if item.package:
            jump = Gtk.Button(icon_name="mlm-go-jump-symbolic", valign=Gtk.Align.CENTER,
                              tooltip_text="Show it where it's managed")
            jump.add_css_class("flat")
            jump.connect("clicked", lambda *_: self.jump_to_package(item.path or item.package))
            row.add_suffix(jump)
        else:
            row.add_suffix(Gtk.Box(width_request=34))   # keeps the sizes lined up
        row.set_tooltip_text(f"{item.name}: {core.human_size(item.size)}, {item.size / total:.1%} of the total")
        return row

    def jump_to_package(self, key):
        """Open an add-on (its folder, or its package name) where it's managed (Aircraft, Liveries
        or Add-ons) and point it out."""
        p = next((p for p in self.packages if p.path == key), None) or \
            next((p for p in self.packages if p.name == key), None)
        if p is None:
            self.toast("That add-on isn't installed any more")
            return
        name, path = p.name, p.path
        target = None
        if p.category == "Aircraft":
            self.stack.set_visible_child_name("aircraft")
            self.aircraft_search.set_text("")
            self._apply_aircraft_search()
            target = next((r for _, r in getattr(self, "_aircraft_rows", [])
                           if getattr(r, "package", None) is not None and r.package.path == path), None)
        elif p.category == "Liveries":
            self.stack.set_visible_child_name("all")
            self.select_livery_filter("all")
            self.all_search.set_text("")
            self._apply_all_search()
            for g in getattr(self, "_groups", []):
                for r in g.rows:
                    if (r.livery is None and r.package.path == path) or \
                            (r.livery is not None and r.livery.pkg_path == path):
                        target = target or r
        if target is None:   # anything else, or not found above: the Add-ons tab lists every package
            self.stack.set_visible_child_name("addons")
            self._select_addon_cat("all")
            self.addon_search.set_text("")
            self._apply_addon_filter()
            target = next((r for g in getattr(self, "_addon_groups", []) for r in g.rows
                           if r.package.path == path), None)
        if target is not None:
            GLib.timeout_add(200, self._flash, target)

    def _flash(self, widget):
        widget.grab_focus()          # the scrolled view follows the focus
        widget.add_css_class("flash")
        GLib.timeout_add(1800, lambda: (widget.remove_css_class("flash"), False)[1])
        return False

    def _storage_parts(self, width):
        """[(x, w, key, label, bytes)] for the split bar, 2px gaps between parts."""
        rep = self.storage_report
        if not rep or not rep.total:
            return []
        parts = rep.by_category()
        gap = 2
        usable = width - gap * (len(parts) - 1)
        out, x = [], 0.0
        for key, label, n in parts:
            w = usable * n / rep.total
            out.append((x, w, key, label, n))
            x += w + gap
        return out

    def _draw_storage_bar(self, _area, cr, width, height):
        total = self.storage_report.total if self.storage_report else 0
        layout = self.storage_bar.create_pango_layout("")
        for x, w, key, _label, n in self._storage_parts(width):
            rgb = storage_rgb(key)
            cr.set_source_rgb(*rgb)
            _rounded(cr, x, 0, w, height, 4)
            cr.fill()
            layout.set_text(f"{n / total:.0%}", -1)
            tw, th = layout.get_pixel_size()
            if tw + 16 <= w:   # a part too narrow for its share prints none (it's in the legend)
                cr.set_source_rgb(*_ink_on(rgb))
                cr.move_to(x + 8, (height - th) / 2)
                PangoCairo.show_layout(cr, layout)

    def _storage_bar_tip(self, area, x, _y, _kb, tip):
        total = self.storage_report.total if self.storage_report else 0
        for px, w, _key, label, n in self._storage_parts(area.get_width()):
            if px <= x <= px + w + 2:
                tip.set_text(f"{label}: {core.human_size(n)} ({n / total:.1%})")
                return True
        return False
