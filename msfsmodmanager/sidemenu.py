"""Side-menu helpers for the main window."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Pango  # noqa: E402

from .widgets import _rounded, storage_rgb  # noqa: E402


class SideMenuMixin:
    # ---------------- pages

    # ---------------- side menus

    def _with_side_menu(self, page, bottom=None):
        """page with a side menu on its left. Returns (whole page, box the menu goes in)."""
        outer = Gtk.Box()
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=230)
        holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.append(Gtk.ScrolledWindow(child=holder, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        if bottom is not None:
            side.append(bottom)
        outer.append(side)
        outer.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        page.set_hexpand(True)
        outer.append(page)
        return outer, holder

    def _side_menu(self, holder, entries, selected, on_select):
        """Fill holder with a menu. entries: dicts with key, label, and optionally icon, swatch
        (a storage kind's colour), count, header (a heading above it), sub (indented, smaller).
        on_select(key) runs when the person picks one. Returns the ListBox."""
        while (c := holder.get_first_child()) is not None:
            holder.remove(c)
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        lb.add_css_class("navigation-sidebar")
        lb.set_header_func(self._side_menu_header)
        pick = None
        for e in entries:
            box = Gtk.Box(spacing=10, margin_top=2 if e.get("sub") else 4, margin_bottom=2 if e.get("sub") else 4,
                          margin_start=26 if e.get("sub") else 0)
            if e.get("swatch"):
                sw = Gtk.DrawingArea(content_width=12, content_height=12, valign=Gtk.Align.CENTER)
                sw.set_draw_func(lambda _a, cr, w, h, k=e["swatch"]: (
                    cr.set_source_rgb(*storage_rgb(k)), _rounded(cr, 0, 0, w, h, 3), cr.fill()))
                box.append(sw)
            elif e.get("icon"):
                box.append(Gtk.Image(icon_name=e["icon"]))
            lab = Gtk.Label(label=e["label"], xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                            tooltip_text=e.get("tooltip") or e["label"])
            box.append(lab)
            if e.get("count") not in (None, ""):
                cnt = Gtk.Label(label=str(e["count"]))
                cnt.add_css_class("dim-label")
                box.append(cnt)
            if e.get("sub"):
                lab.add_css_class("caption")
            row = Gtk.ListBoxRow(child=box)
            row.key, row.heading = e["key"], e.get("header")
            lb.append(row)
            if e["key"] == selected:
                pick = row
        if pick is not None:
            lb.select_row(pick)
        lb.connect("row-selected", lambda _lb, row: row is not None and on_select(row.key))
        holder.append(lb)
        return lb

    @staticmethod
    def _side_menu_header(row, before):
        if getattr(row, "heading", None):
            lab = Gtk.Label(label=row.heading, xalign=0, margin_start=12, margin_top=12, margin_bottom=4)
            lab.add_css_class("dim-label")
            lab.add_css_class("caption-heading")
            row.set_header(lab)
        else:
            row.set_header(None)

    @staticmethod
    def _side_select(lb, key):
        row = lb.get_first_child() if lb is not None else None
        while row is not None:
            if getattr(row, "key", None) == key:
                lb.select_row(row)
                return True
            row = row.get_next_sibling()
        return False
