"""GTK4 / libadwaita desktop app."""
import html
import os
import re
import sys
import threading
import traceback

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from . import __version__, aircraft, core, installers, storage  # noqa: E402
from . import help as helpdoc  # noqa: E402
from . import airports, backup, companions, convert, launcher, names, store  # noqa: E402
from .backup_dialogs import BackupDialog, RestoreDialog  # noqa: E402
from dataclasses import replace as dc_replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402

try:
    from . import pictures  # needs GdkPixbuf, which the app has anyway
except Exception:  # pragma: no cover
    pictures = None

APP_ID = "io.github.JonathanClark_AGASD.MSFSModManager"
PROJECT_URL = "https://github.com/JonathanClark-AGASD/MSFSModManager"
ROW_THUMB_W, ROW_THUMB_H = 112, 63
# View → Picture Size: list-row picture (w, h)
PICTURE_SIZES = {"small": (80, 45), "medium": (112, 63), "large": (176, 99)}


def set_picture_size(name):
    global ROW_THUMB_W, ROW_THUMB_H
    ROW_THUMB_W, ROW_THUMB_H = PICTURE_SIZES.get(name, PICTURE_SIZES["medium"])


# Storage chart colours, one per kind in storage.CATEGORIES order (fixed, so a kind keeps its
# colour whatever is installed). Checked for colour-blind separation and contrast with the
# data-viz palette validator, separately for light and dark.
STORAGE_COLORS = {
    False: ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"),
    True: ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
}
STORAGE_KEYS = [k for k, _ in storage.CATEGORIES]


def storage_rgb(cat):
    hexv = STORAGE_COLORS[Adw.StyleManager.get_default().get_dark()][STORAGE_KEYS.index(cat)]
    return tuple(int(hexv[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _ink_on(rgb):
    """White or near-black text, whichever reads better on this fill."""
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return (0.1, 0.1, 0.1) if (lum + 0.05) / 0.06 > 1.05 / (lum + 0.05) else (1, 1, 1)


def _rounded(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -1.5708, 0)
    cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
    cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    cr.arc(x + r, y + r, r, 3.1416, 4.7124)
    cr.close_path()

CSS = b"""
.tag { font-size: 0.8em; font-weight: bold; padding: 1px 8px; border-radius: 99px;
        background: alpha(@accent_bg_color, 0.18); color: @accent_color; }
.tag.builtin { background: alpha(@window_fg_color, 0.10); color: alpha(@window_fg_color, 0.75); }
.tag.legacy { background: alpha(@warning_bg_color, 0.25); color: @warning_color; }
.tag.converted { background: alpha(@success_bg_color, 0.25); color: @success_color; }
.tag.beta { background: alpha(@accent_bg_color, 0.25); color: @accent_color; }
.conflict-tag { padding: 0; min-height: 0; background: none; }
.tag.only2024 { background: alpha(@purple_3, 0.22); color: mix(@purple_4, @window_fg_color, 0.35); }
.row-thumb { border-radius: 6px; }
.drop-hint { border: 2px dashed alpha(@accent_color, 0.6); border-radius: 18px;
             background: alpha(@accent_bg_color, 0.08); }
.log-view { font-family: monospace; font-size: 0.9em; }
.choice { padding: 6px; border-radius: 10px; }
.choice picture { border-radius: 6px; }
.preview-frame { border-radius: 10px; }
.storage-hero { font-size: 48px; font-weight: 700; }
.storage-stat { font-size: 1.4em; font-weight: 600; }
.size-col { font-feature-settings: "tnum"; }
.flash { background-color: alpha(@accent_bg_color, 0.35); }
.help-page { padding: 6px 4px 24px 4px; }
.help-code { font-family: monospace; padding: 10px 12px; }
.help-sub { padding-left: 18px; }
row.program-off .title, row.program-off .subtitle { opacity: 0.55; }
"""


# ------------------------------------------------------------------ thumbnails

class Thumbs:
    """Loads scaled thumbnails off the main thread and caches them."""

    def __init__(self):
        self.cache = {}
        self.waiting = {}
        self.lock = threading.Lock()

    def get(self, path, w, h, picture):
        key = (path, w)
        if not path:
            return
        if key in self.cache:
            picture.set_paintable(self.cache[key])
            return
        with self.lock:
            if key in self.waiting:
                self.waiting[key].append(picture)
                return
            self.waiting[key] = [picture]
        threading.Thread(target=self._load, args=(path, w, h, key), daemon=True).start()

    def _load(self, path, w, h, key):
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, w * 2, h * 2, True)
        except GLib.Error:
            pb = None
        GLib.idle_add(self._done, key, pb)

    def _done(self, key, pb):
        tex = Gdk.Texture.new_for_pixbuf(pb) if pb else None
        if tex:
            self.cache[key] = tex
        with self.lock:
            pics = self.waiting.pop(key, [])
        for p in pics:
            if tex:
                p.set_paintable(tex)
        return False


    def forget(self, path):
        for key in [k for k in self.cache if k[0] == path]:
            del self.cache[key]


THUMBS = Thumbs()


def placeholder_picture(w, h, css=None):
    pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
    pic.set_size_request(w, h)
    if css:
        pic.add_css_class(css)
    return pic


def pill(text, css=None):
    lbl = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    lbl.add_css_class("tag")
    if css:
        lbl.add_css_class(css)
    return lbl


def only2024_pill():
    """Marks an add-on in Community2024: MSFS 2024 loads it, MSFS 2020 doesn't."""
    tag = pill("2024 only", "only2024")
    tag.set_tooltip_text("In the Community2024 folder: MSFS 2024 loads it, MSFS 2020 doesn't")
    return tag


def plural(n, one="livery", many="liveries"):
    return f"{n} {one if n == 1 else many}"


def describe(lv):
    bits = [b for b in (lv.registration, lv.airline) if b]
    return " · ".join(bits) if bits else lv.package


# ------------------------------------------------------------------ install dialog

class InstallDialog(Adw.Dialog):
    """Shows progress while downloads are installed one after another."""

    def __init__(self, win, sources, replace=False):
        super().__init__(title="Installing", content_width=620, content_height=440)
        self.win, self.sources, self.replace = win, list(sources), replace
        self.conflicts, self.ok, self.failed = [], [], []
        view = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False)
        self.close_btn = Gtk.Button(label="Close", sensitive=False)
        self.close_btn.add_css_class("suggested-action")
        self.close_btn.connect("clicked", lambda *_: self.close())
        hb.pack_end(self.close_btn)
        self.spinner = Adw.Spinner()
        hb.pack_start(self.spinner)
        view.add_top_bar(hb)
        self.bar = Gtk.ProgressBar(margin_start=14, margin_end=14, margin_top=4, show_text=False)
        self._pulsing = 0
        view.add_top_bar(self.bar)
        self.buf = Gtk.TextBuffer()
        tv = Gtk.TextView(buffer=self.buf, editable=False, cursor_visible=False, monospace=True,
                          wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=12, bottom_margin=12,
                          left_margin=14, right_margin=14)
        tv.add_css_class("log-view")
        self.tv = tv
        sw = Gtk.ScrolledWindow(child=tv, vexpand=True)
        view.set_content(sw)
        self.set_child(view)
        self.set_can_close(False)
        threading.Thread(target=self._run, daemon=True).start()

    def log(self, msg):
        GLib.idle_add(self._append, msg)

    def progress(self, frac):
        """Called from the worker thread: a fraction, or None while the length is unknown."""
        GLib.idle_add(self._set_progress, frac)

    def _set_progress(self, frac):
        if frac is None:
            if not self._pulsing:
                self._pulsing = GLib.timeout_add(120, lambda: (self.bar.pulse(), True)[1])
        else:
            self._stop_pulse()
            self.bar.set_fraction(min(1.0, frac))
        return False

    def _stop_pulse(self):
        if self._pulsing:
            GLib.source_remove(self._pulsing)
            self._pulsing = 0

    def _append(self, msg):
        end = self.buf.get_end_iter()
        self.buf.insert(end, msg + "\n")
        self.tv.scroll_to_mark(self.buf.create_mark(None, self.buf.get_end_iter(), False), 0, False, 0, 1)
        return False

    def _run(self):
        community = core.community_path()
        for src in self.sources:
            name = os.path.basename(src.rstrip("/"))
            self.log(f"── {name}")
            try:
                self.progress(None)
                out = core.install(src, community=community, replace=self.replace, log=self.log,
                                   progress=self.progress)
                self.progress(1.0)
                for p in out:
                    self.log(f"✔ Installed as {os.path.basename(p)}")
                self.ok.append(name)
            except core.AlreadyInstalled as e:
                self.conflicts.append((src, e))
                self.log(f"• Skipped: {e}")
            except core.InstallError as e:
                self.failed.append(name)
                self.log(f"✘ {e}")
            except Exception as e:  # keep the app alive, show what happened
                self.failed.append(name)
                self.log(f"✘ Unexpected error: {e}")
                self.log(traceback.format_exc(limit=3))
            self.log("")
        GLib.idle_add(self._finished)

    def _finished(self):
        self._stop_pulse()
        self.bar.set_fraction(1.0 if not self.failed else self.bar.get_fraction())
        self.spinner.set_visible(False)
        self.close_btn.set_sensitive(True)
        self.set_can_close(True)
        self.set_title("Done" if not self.failed else "Finished with problems")
        self.win.refresh()
        if self.ok:
            self.win.toast(f"Installed {len(self.ok)} download{'s' if len(self.ok) != 1 else ''}. "
                           "Restart MSFS to see new liveries.")
        if self.conflicts:
            self._ask_replace()
        return False

    def _ask_replace(self):
        lines = []
        for src, e in self.conflicts:
            what = {"newer": f"update v{e.old} → v{e.new}",
                    "older": f"⚠ older than the installed v{e.old}",
                    "same": f"same version (v{e.new})"}.get(e.change, "already installed")
            lines.append(f"• {os.path.basename(src)}: {what}")
        updates = all(e.change == "newer" for _, e in self.conflicts)
        heading = "Updates available" if updates else "Already installed"
        body = "\n".join(lines) + "\n\n" + ("Install the new versions? The old ones go to the trash."
                                            if updates else
                                            "Replace the installed copies? The old ones go to the trash.")
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", "Keep Existing")
        dlg.add_response("replace", "Update" if updates else "Replace")
        dlg.set_response_appearance("replace", Adw.ResponseAppearance.SUGGESTED if updates
                                    else Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("replace" if updates else "cancel")

        def on_resp(_d, resp):
            if resp == "replace":
                self.close()
                InstallDialog(self.win, [src for src, _ in self.conflicts], replace=True).present(self.win)
        dlg.connect("response", on_resp)
        dlg.present(self)


# ------------------------------------------------------------------ main window

class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="MSFS 24 Mod Manager", default_width=1180, default_height=780)
        self.liveries = []
        self.variant = "all"
        self.pending_removals = []
        self.connect("close-request", self._on_close)
        GLib.timeout_add_seconds(10, self._watch_sim)

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        self.toasts.set_child(view)

        hb = Adw.HeaderBar()
        install_menu = Gio.Menu()
        install_menu.append("Run Windows Installer…", "win.run-installer")
        add = Adw.SplitButton(label="Install…", menu_model=install_menu,
                              tooltip_text="Install liveries and add-ons from downloads (.zip, .rar, .7z)",
                              dropdown_tooltip="More ways to install, such as a Windows installer (.exe or .msi)")
        add.add_css_class("suggested-action")
        add.connect("clicked", self.on_add)
        hb.pack_start(add)
        self.install_button = add
        self.launching = None       # a launcher.Launch while the sim is starting
        self.play_menu = Gio.Menu()
        self.play_button = Adw.SplitButton(menu_model=self.play_menu,
                                           dropdown_tooltip="Start MSFS with an add-on profile")
        self.play_content = Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Launch MSFS")
        self.play_button.set_child(self.play_content)
        self.play_button.connect("clicked", lambda *_: self.launch_sim())
        hb.pack_start(self.play_button)
        act = Gio.SimpleAction.new("launch-profile", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.launch_sim(v.get_string()))
        self.add_action(act)
        menu = Gio.Menu()
        menu.append("Refresh", "win.refresh")
        menu.append("Preferences", "win.preferences")
        sizes = Gio.Menu()
        for key, label in (("small", "Small"), ("medium", "Medium"), ("large", "Large")):
            sizes.append(label, f"win.picture-size::{key}")
        menu.append_submenu("Picture Size", sizes)
        menu.append("Run Windows Installer…", "win.run-installer")
        menu.append("Open Community Folder", "win.open-community")
        menu.append("Back Up…", "win.back-up")
        menu.append("Restore…", "win.restore")
        menu.append("Help", "win.help")
        menu.append("About MSFS 24 Mod Manager", "win.about")
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda *_: self.refresh())
        hb.pack_end(refresh)

        size = os.environ.get("MLM_PICTURE_SIZE") or core.load_settings().get("picture_size", "medium")
        set_picture_size(size)
        act = Gio.SimpleAction.new_stateful("picture-size", GLib.VariantType.new("s"), GLib.Variant("s", size))
        act.connect("activate", self.on_picture_size)
        self.add_action(act)
        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        hb.set_title_widget(switcher)
        view.add_top_bar(hb)

        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self.on_banner)
        view.add_top_bar(self.banner)

        self.stack.add_titled_with_icon(self._build_aircraft_page(), "aircraft", "Aircraft", "mlm-airplane-symbolic")
        self.stack.add_titled_with_icon(self._build_all_page(), "all", "Liveries", "mlm-list-symbolic")
        self.stack.add_titled_with_icon(self._build_addons_page(), "addons", "Add-ons", "mlm-addon-symbolic")
        self.stack.add_titled_with_icon(self._build_storage_page(), "storage", "Storage",
                                        "mlm-drive-harddisk-symbolic")
        # first-run screen when the Community folder can't be found
        self.outer = Gtk.Stack()
        self.outer.add_named(self.stack, "app")
        choose = Gtk.Button(label="Choose Community Folder…", halign=Gtk.Align.CENTER)
        choose.add_css_class("pill")
        choose.add_css_class("suggested-action")
        choose.connect("clicked", lambda *_: self.choose_community())
        self.setup_page = Adw.StatusPage(
            icon_name="mlm-airplane-symbolic", title="MSFS 2024 Community folder not found",
            description="The Steam version of Microsoft Flight Simulator 2024 wasn't found in your Steam "
                        "libraries. If it's installed somewhere else, choose its Community folder. "
                        "Start the sim once first so it creates the folder.",
            child=choose)
        self.outer.add_named(self.setup_page, "setup")
        view.set_content(self.outer)
        self.set_content(self.toasts)

        for name, cb in (("refresh", lambda *_: self.refresh()),
                         ("open-community", self.on_open_community),
                         ("about", self.on_about),
                         ("help", lambda *_: HelpDialog(self).present(self)),
                         ("preferences", lambda *_: self.show_preferences()),
                         ("back-up", lambda *_: BackupDialog(self).present(self)),
                         ("restore", lambda *_: RestoreDialog(self).present(self)),
                         ("run-installer", lambda *_: self.run_installer())):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._fill_storage())

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        drop.connect("enter", lambda *_: (self.stack.add_css_class("drop-hint"), Gdk.DragAction.COPY)[1])
        drop.connect("leave", lambda *_: self.stack.remove_css_class("drop-hint"))
        self.add_controller(drop)

        self.refresh()
        last = backup.last_restore()
        if last and last[2]:
            self.toast("A restore was interrupted. Undo it under Menu → Restore…")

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

    def _build_all_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.aircraft_filter = "all"
        self.livery_menu = None
        top = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        self.all_status = Gtk.Label(hexpand=True, xalign=0, valign=Gtk.Align.START, margin_top=8)
        self.all_status.add_css_class("dim-label")
        top.append(self.all_status)
        side, self.all_search = self._search_side("Search liveries", self._apply_all_search)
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

    # ---------------- data

    def refresh(self):
        found = bool(core.community_path(refresh=True))
        self.outer.set_visible_child_name("app" if found else "setup")
        self.liveries = core.scan_all()
        self.packages = core.scan_packages()
        self._livery_sizes = {}
        self._study_conversions()
        self._fill_all()
        self._fill_aircraft()
        self._fill_addons()
        self._update_banner()
        self._scan_storage()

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

    def _update_play(self, running=None):
        if self.launching:
            label, tip, ready = "Starting MSFS…", "Waiting for the sim to start", False
        elif core.sim_running() if running is None else running:
            label, tip, ready = "MSFS Is Running", "Microsoft Flight Simulator 2024 is running", False
        else:
            label, tip, ready = ("Launch MSFS", "Start Microsoft Flight Simulator 2024 through Steam, with "
                                                "the Linux side programs switched on in Side Programs", True)
        self.play_content.set_label(label)
        self.play_button.set_tooltip_text(tip)
        self.play_button.set_sensitive(ready)

    def launch_sim(self, profile=None):
        if self.launching:
            return
        try:
            self.launching, result = launcher.begin(profile)
        except (core.InstallError, OSError) as e:
            self.toast(f"MSFS wasn't started: {e}")
            if profile:
                self.refresh()      # part of the profile may have been applied
            else:
                self._update_play()
            return
        self.toast((self._profile_message(profile, *result) + ". " if result else "") + "Starting MSFS…")
        if profile:
            self.refresh()
        self._update_play()
        GLib.timeout_add_seconds(3, self._poll_launch)

    def _poll_launch(self):
        launch = self.launching

        def work():
            try:
                got = launch.tick()
            except Exception as e:      # never leave the button stuck on Starting
                traceback.print_exc()
                got = "error", [], [str(e)]
            GLib.idle_add(self._launch_ticked, *got)
        threading.Thread(target=work, daemon=True).start()
        return False

    def _launch_ticked(self, state, started, failed):
        if state == "waiting":
            GLib.timeout_add_seconds(3, self._poll_launch)
            return False
        self.launching = None
        if state == "failed":
            self.toast("Couldn't open Steam to start MSFS")
        elif state == "timeout":
            self.toast(f"MSFS didn't start within {launcher.TIMEOUT // 60} minutes, "
                       "so no side programs were started")
        elif failed:
            self.toast(f"Couldn't start {'; '.join(failed)}")
        elif started:
            self.toast(f"Started {', '.join(started)}")
        self._update_play(True if state == "running" else None)
        return False

    def _update_banner(self):
        self._update_play()
        legacy = [lv for lv in self.liveries if lv.path in getattr(self, "convertible", {})]
        self._legacy = legacy
        if legacy:
            planes = {self.convertible[lv.path].target.title for lv in legacy}
            where = planes.pop() if len(planes) == 1 else "their 2024 aircraft"
            self.banner.set_title(f"{plural(len(legacy), 'livery', 'liveries')} in the old 2020 format "
                                  f"won't load in {where}")
            self.banner.set_button_label("Convert (Beta)")
            self.banner.set_revealed(True)
        elif core.sim_running():
            self.banner.set_title("MSFS is running: changes show up after you restart the sim")
            self.banner.set_button_label(None)
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

    def _variant_match(self, lv):
        return self.variant == "all" or lv.variant in ("", self.variant)

    def _fill_all(self):
        self._pkg_by_path = {p.path: p for p in self.packages}
        while (child := self.all_box.get_first_child()) is not None:
            self.all_box.remove(child)
        groups = core.group_by_aircraft(self.liveries)
        self._groups = []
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
            done = set()
            for lv in sorted(items, key=lambda x: (not x.builtin, x.name.lower())):
                pkg = self._pkg_by_path.get(lv.pkg_path)
                if pkg is not None and len(packs.get(lv.pkg_path, ())) > 1:
                    if lv.pkg_path not in done:      # a pack: one row that opens to its liveries
                        done.add(lv.pkg_path)
                        row = self._pack_row(pkg, sorted(packs[lv.pkg_path], key=lambda x: x.name.lower()))
                        grp.rows.append(row)
                        grp.add(row)
                    continue
                row = self._row(lv, pkg)
                row.livery = lv
                grp.rows.append(row)
                grp.add(row)
            grp.aircraft = ac
            grp.set_visible(self.aircraft_filter in ("all", ac))
            self._groups.append(grp)
            self.all_box.append(grp)
        self._apply_all_search()

    def _pack_row(self, p, lvs):
        """A livery pack: switch, picture, rename and remove for the whole pack; opens to its liveries."""
        exp = Adw.ExpanderRow(title=GLib.markup_escape_text(p.title), title_lines=1, subtitle_lines=1,
                              subtitle=GLib.markup_escape_text(
                                  f"Pack of {plural(len(lvs))} · {core.human_size(p.size)}  —  {p.name}"))
        exp.livery, exp.package, exp.children = None, p, []
        pic = placeholder_picture(ROW_THUMB_W, ROW_THUMB_H, "row-thumb")
        pic.set_valign(Gtk.Align.CENTER)
        pic.set_margin_top(6)
        pic.set_margin_bottom(6)
        THUMBS.get(p.thumbnail or lvs[0].thumbnail, ROW_THUMB_W, ROW_THUMB_H, pic)
        exp.add_prefix(Adw.Clamp(child=pic, maximum_size=ROW_THUMB_W, tightening_threshold=ROW_THUMB_W))
        suffixes = [only2024_pill()] if p.only2024 else []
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
        return exp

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
        pic = placeholder_picture(ROW_THUMB_W, ROW_THUMB_H, "row-thumb")
        pic.set_valign(Gtk.Align.CENTER)
        pic.set_margin_top(6)
        pic.set_margin_bottom(6)
        THUMBS.get(lv.thumbnail, ROW_THUMB_W, ROW_THUMB_H, pic)
        row.add_prefix(Adw.Clamp(child=pic, maximum_size=ROW_THUMB_W, tightening_threshold=ROW_THUMB_W))
        if lv.only2024 and (pkg is not None or lv.builtin):   # a pack's liveries: the pack row has the tag
            row.add_suffix(only2024_pill())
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
        mine = aircraft.installed_aircraft(self.packages, self.liveries)
        stock = aircraft.default_aircraft() if core.community_path() else []
        local = sum(s.installed for s in stock)
        self.aircraft_status.set_label(f"{len(mine)} add-on · {len(stock)} stock"
                                       + (f" ({local} installed)" if local else ""))
        self._aircraft_rows = []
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
            row.search_text = " ".join((a.package.title, a.package.creator, a.package.name)).lower()
            grp.add(row)
            self._aircraft_rows.append((grp, row))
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

    def show_liveries_for(self, a):
        folders = {f.upper() for f in a.folders}
        name = next(((core.MADDOG_AIRCRAFT if lv.is_maddog else lv.aircraft) for lv in self.liveries
                     if lv.aircraft.upper() in folders), None)
        self.stack.set_visible_child_name("all")
        if name:
            self.select_livery_filter(name)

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
            dlg.present(self)
            return
        label = {"protontricks": "protontricks", "protontricks-flatpak": "protontricks (Flatpak)",
                 "proton": "the sim's Proton build"}[how[0]]
        name = os.path.basename(path)
        body = (f"{name} will run inside Microsoft Flight Simulator 2024's own Windows setup (its Proton "
                f"prefix), using {label}. Its install lands where the sim expects it, as on Windows.\n\n"
                "Only run installers you trust. A program run there can change anything in the sim's "
                "Windows setup, including other add-ons.")
        dlg = Adw.AlertDialog(heading=f"Run {name}?", body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("run", "Run Installer")
        dlg.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "run" and InstallerDialog(self, path, how).present(self))
        dlg.present(self)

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
        note = Gtk.Label(xalign=0, wrap=True, label=(
            "Add-on sizes come from each package's file list. The rolling cache and other sim content are "
            "managed by the sim: change the cache size in MSFS's settings, and remove content with its "
            "Content Manager."))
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

    # ---------------- add-ons page

    CATEGORY_ICONS = {"Aircraft": "mlm-airplane-symbolic", "Liveries": "mlm-applications-graphics-symbolic",
                      "Scenery": "mlm-mark-location-symbolic", "Utilities & Mods": "mlm-applications-utilities-symbolic"}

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
        for cat in core.CATEGORY_ORDER:
            if cat not in by_cat:
                continue
            grp = Adw.PreferencesGroup(title=GLib.markup_escape_text(cat))
            grp.category = cat
            grp.rows = []
            for p in sorted(by_cat[cat], key=lambda x: x.title.lower()):
                row = self._addon_row(p)
                grp.add(row)
                grp.rows.append(row)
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
                             width_request=ROW_THUMB_W, height_request=min(ROW_THUMB_H, 63),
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
            empty.add_css_class("dim-label")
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

    def _launch_program(self, button, prog):
        try:
            companions.launch(prog)
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't start {prog.name}: {e}")
            return
        self.toast(f"Starting {prog.name}… (it can take a few seconds to appear)")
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

    STORE_ICONS = {"SCENERY": "mlm-mark-location-symbolic", "AIRCRAFT": "mlm-airplane-symbolic",
                   "LIVERY": "mlm-applications-graphics-symbolic"}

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
                         width_request=ROW_THUMB_W, height_request=min(ROW_THUMB_H, 63), margin_top=6, margin_bottom=6)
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
            pic = placeholder_picture(ROW_THUMB_W, ROW_THUMB_H, "row-thumb")
            pic.set_valign(Gtk.Align.CENTER)
            pic.set_margin_top(6)
            pic.set_margin_bottom(6)
            THUMBS.get(p.thumbnail, ROW_THUMB_W, ROW_THUMB_H, pic)
            row.add_prefix(Adw.Clamp(child=pic, maximum_size=ROW_THUMB_W, tightening_threshold=ROW_THUMB_W))
        else:
            icon = Gtk.Image(icon_name=self.CATEGORY_ICONS.get(p.category, "mlm-package-x-generic-symbolic"),
                             pixel_size=32, width_request=ROW_THUMB_W, height_request=ROW_THUMB_H,
                             margin_top=6, margin_bottom=6)
            icon.add_css_class("dim-label")
            row.add_prefix(icon)
        if p.only2024:
            row.add_suffix(only2024_pill())
        if not p.enabled:
            row.add_suffix(pill("Disabled", "builtin"))
        if p.path in getattr(self, "_conflict_paths", {}):
            row.add_suffix(self._conflict_tag(self._conflict_paths[p.path], p))
        if extra is not None:
            row.add_suffix(extra)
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
        self._confirm_removal(f"Remove {p.title}?", body, lambda: core.remove_package(p))

    # ---------------- health check

    HEALTH_ICONS = {"nested": "mlm-go-jump-symbolic", "layout": "mlm-list-symbolic",
                    "no-aircraft": "mlm-airplane-symbolic", "aircraft-off": "mlm-airplane-symbolic",
                    "empty": "mlm-package-x-generic-symbolic", "not-package": "mlm-package-x-generic-symbolic",
                    "leftovers": "mlm-drive-harddisk-symbolic"}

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

    # ---------------- removal (undo / trash / delete permanently)

    def _confirm_removal(self, heading, body, do_remove):
        body += ("\n\nRemove moves it to the trash, and you can undo it right away. "
                 "Delete Permanently frees the space now and can't be undone.")
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete Permanently")
        dlg.add_response("remove", "Remove")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("remove")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp == "remove":
                self._remove(do_remove, permanent=False)
            elif resp == "delete":
                self._confirm_delete(do_remove)
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _confirm_delete(self, do_remove):
        dlg = Adw.AlertDialog(heading="Delete permanently?",
                              body="It won't go to the trash, and it can't be brought back. "
                                   "You'd have to download and install it again.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete Permanently")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "delete" and self._remove(do_remove, permanent=True))
        dlg.present(self)

    def _remove(self, do_remove, permanent):
        try:
            r = do_remove()
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't remove: {e}")
            self.refresh()
            return
        self.refresh()
        if permanent:
            threading.Thread(target=self._finish_removal, args=(r, True), daemon=True).start()
            self.toast(f"Deleted {r.label} permanently")
            return
        self.pending_removals.append(r)
        t = Adw.Toast(title=GLib.markup_escape_text(f"Removed {r.label}"), button_label="Undo", timeout=10)
        t.undone = False

        def on_undo(*_):
            t.undone = True
            try:
                r.undo()
                self.pending_removals.remove(r)
                self.toast(f"Restored {r.label}")
            except (core.InstallError, OSError) as e:
                self.toast(f"Couldn't undo: {e}")
            self.refresh()

        def on_dismissed(*_):
            if not t.undone and r in self.pending_removals:
                self.pending_removals.remove(r)
                threading.Thread(target=self._finish_removal, args=(r, False), daemon=True).start()
        t.connect("button-clicked", on_undo)
        t.connect("dismissed", on_dismissed)
        self.toasts.add_toast(t)

    def _finish_removal(self, r, permanent):
        try:
            r.finish(permanent=permanent)
        except (core.InstallError, OSError) as e:
            GLib.idle_add(self.toast, f"Couldn't finish removing {r.label}: {e}")

    def _on_close(self, *_):
        for r in list(self.pending_removals):
            try:
                r.finish()
            except (core.InstallError, OSError):
                pass   # left in the holding folder; trashed next start
        self.pending_removals.clear()
        return False

    def _watch_sim(self):
        if not getattr(self, "_legacy", None):
            self._update_banner()
        else:
            self._update_play()
        return True

    # ---------------- profiles

    def _fill_profile_menu(self):
        menu = Gio.Menu()
        names = sorted(core.profiles(), key=str.lower)
        if names:
            sec = Gio.Menu()
            for n in names:
                item = Gio.MenuItem.new(n, None)
                item.set_action_and_target_value("win.apply-profile", GLib.Variant.new_string(n))
                sec.append_item(item)
            menu.append_section("Switch to", sec)
        menu.append("Save Current Setup as Profile…", "win.save-profile")
        if names:
            dels = Gio.Menu()
            for n in names:
                item = Gio.MenuItem.new(n, None)
                item.set_action_and_target_value("win.delete-profile", GLib.Variant.new_string(n))
                dels.append_item(item)
            menu.append_submenu("Delete Profile", dels)
        self.profile_btn.set_menu_model(menu)
        self.play_menu.remove_all()
        sec = Gio.Menu()
        for n in names:
            item = Gio.MenuItem.new(n, None)
            item.set_action_and_target_value("win.launch-profile", GLib.Variant.new_string(n))
            sec.append_item(item)
        if not names:       # an item without an action shows greyed out
            sec.append("No profiles yet (Add-ons → Profiles)", "win.no-profile")
        self.play_menu.append_section("Start with profile", sec)

    def save_profile(self):
        dlg = Adw.AlertDialog(heading="Save profile",
                              body="Saves which add-ons are on and off right now. "
                                   "Add-ons installed later are left alone when you switch to it.")
        entry = Gtk.Entry(placeholder_text="e.g. Maddog flights", activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            name = entry.get_text().strip()
            if resp != "save" or not name:
                return
            core.save_profile(name, self.packages)
            self._fill_profile_menu()
            self.toast(f"Saved profile “{name}”")
        dlg.connect("response", on_resp)
        dlg.present(self)

    def apply_profile(self, name):
        try:
            changed, missing = core.apply_profile(name)
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't switch profile: {e}")
            self.refresh()
            return
        msg = self._profile_message(name, changed, missing)
        if core.sim_running():
            msg += ". Restart MSFS to apply"
        self.toast(msg)
        self.refresh()

    def _profile_message(self, name, changed, missing):
        msg = f"Switched to “{name}”: {changed} add-on{'s' if changed != 1 else ''} changed"
        return msg + (f", {len(missing)} no longer installed" if missing else "")

    def delete_profile(self, name):
        core.delete_profile(name)
        self._fill_profile_menu()
        self.toast(f"Deleted profile “{name}”")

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

    # ---------------- actions

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=5))

    def on_add(self, *_):
        dlg = Gtk.FileDialog(title="Install liveries and add-ons", modal=True)
        f = Gtk.FileFilter(name="Downloads (.zip, .rar, .7z)")
        for pat in ("*.zip", "*.rar", "*.7z", "*.ZIP", "*.RAR", "*.7Z"):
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
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            self.install([p for p in paths if p])
        dlg.open_multiple(self, None, done)

    def on_drop(self, _t, value, *_):
        self.stack.remove_css_class("drop-hint")
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if paths:
            self.install(paths)
        return True

    def install(self, paths):
        InstallDialog(self, paths).present(self)

    def confirm_remove(self, lv):
        self._confirm_removal(f"Remove {lv.name}?", f"From the package {lv.package}.",
                              lambda: core.remove(lv))

    def on_banner(self, *_):
        legacy = getattr(self, "_legacy", [])
        if legacy:
            self.confirm_convert(legacy)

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

    def choose_community(self, then=None):
        dlg = Gtk.FileDialog(title="Choose the MSFS 2024 Community folder", modal=True)
        cur = core.community_path()
        if cur:
            dlg.set_initial_folder(Gio.File.new_for_path(cur))

        def done(d, res):
            try:
                folder = d.select_folder_finish(res)
            except GLib.Error:
                return
            path = folder.get_path()
            if not path:
                return
            if os.path.basename(path.rstrip("/")).lower() != "community":
                self.toast("Pick the folder named Community (inside the sim's Packages folder)")
                return
            core.save_settings(community_path=path)
            self.refresh()
            self.toast("Community folder set")
            if then:
                then()
        dlg.select_folder(self, None, done)

    def show_preferences(self):
        prefs = Adw.PreferencesDialog(title="Preferences")
        page = Adw.PreferencesPage()
        grp = Adw.PreferencesGroup(title="MSFS 2024 Community Folder",
                                   description="Found automatically from your Steam libraries "
                                               "(including Flatpak Steam and other drives). "
                                               "Set it by hand if your sim is installed somewhere unusual.")
        custom = core.load_settings().get("community_path")
        detected = core.detect_community_path()
        row = Adw.ActionRow(title="In use", subtitle=GLib.markup_escape_text(core.community_path() or "Not found"),
                            subtitle_selectable=True)
        row.add_prefix(Gtk.Image(icon_name="folder-symbolic"))
        grp.add(row)
        det = Adw.ActionRow(title="Detected",
                            subtitle=GLib.markup_escape_text(detected or "Nothing found automatically"))
        grp.add(det)
        if core.community_path():
            c24 = Adw.ActionRow(title="2024-only add-ons (Community2024, next to it)",
                                subtitle=GLib.markup_escape_text(core.community2024_path()),
                                subtitle_selectable=True)
            if not os.path.isdir(core.community2024_path()):
                c24.set_subtitle(GLib.markup_escape_text(core.community2024_path() + "  (not there yet)"))
            grp.add(c24)
        btns = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=12)
        reset = Gtk.Button(label="Use Detected", sensitive=bool(custom and detected))

        def on_reset(*_):
            core.save_settings(community_path=None)
            self.refresh()
            prefs.close()
            self.toast("Using the detected Community folder")
        reset.connect("clicked", on_reset)
        pick = Gtk.Button(label="Choose…")
        pick.add_css_class("suggested-action")
        pick.connect("clicked", lambda *_: (prefs.close(), self.choose_community()))
        btns.append(reset)
        btns.append(pick)
        grp.add(btns)
        page.add(grp)
        hold = Adw.PreferencesGroup(title="Disabled Add-ons",
                                    description="Switched-off packages wait here, next to Community, "
                                                "where MSFS doesn't load them. Ones from Community2024 "
                                                "wait in their own folder, so they go back there.")
        hold.add(Adw.ActionRow(title="Holding folder",
                               subtitle=GLib.markup_escape_text(core.disabled_path() if core.community_path() else "—"),
                               subtitle_selectable=True))
        if core.community_path():
            hold.add(Adw.ActionRow(title="For Community2024",
                                   subtitle=GLib.markup_escape_text(core.disabled_path(core.community2024_path())),
                                   subtitle_selectable=True))
        page.add(hold)
        prefs.add(page)
        prefs.present(self)

    def after_restore(self):
        """Settings, names and pictures may all have changed: show them."""
        size = core.load_settings().get("picture_size", "medium")
        set_picture_size(size)
        self.lookup_action("picture-size").set_state(GLib.Variant("s", size))
        for tg in getattr(self, "_size_switches", []):
            tg.set_active_name(size)
        THUMBS.cache.clear()
        self.refresh()

    def on_open_community(self, *_):
        Gtk.FileLauncher.new(Gio.File.new_for_path(core.community_path())).launch(self, None, None)

    def on_about(self, *_):
        about = Adw.AboutDialog(application_name="MSFS 24 Mod Manager", application_icon=APP_ID,
                                version=f"{__version__} (early build)", developer_name="Made with Claude",
                                comments="Install and manage MSFS 2024 liveries and add-ons on Linux, with full support "
                                         "for Fly the Maddog X liveries in every format.\n\n"
                                         "This is an early build (before 1.0). Expect rough edges, and "
                                         "please report problems.",
                                website=PROJECT_URL, issue_url=PROJECT_URL + "/issues",
                                license_type=Gtk.License.MIT_X11)
        about.present(self)


class InstallDialogConvert(InstallDialog):
    """Converts installed 2020-format Maddog liveries in place."""

    def __init__(self, win, liveries):
        self.liveries = liveries
        super().__init__(win, [])
        self.set_title("Converting")

    def _run(self):
        for lv in self.liveries:
            self.log(f"── {lv.name}")
            try:
                self.progress(None)
                new = convert.convert_installed(lv, log=self.log, all_targets=self.win.convert_targets)
                self.log(f"✔ Now {os.path.basename(new)}")
                self.ok.append(lv.name)
            except Exception as e:
                self.failed.append(lv.name)
                self.log(f"✘ {e}")
            self.log("")
        GLib.idle_add(self._finished)


def ask_start_options(parent, heading, ok, args, suggested, done):
    """Ask for a Windows program's extra arguments; done(args) when confirmed."""
    body = "Extra options passed to the program when it starts. Most programs need none."
    if suggested:
        body = (f"This looks like an Electron app. Under Proton these usually need {suggested}, "
                "or no window appears.")
    dlg = Adw.AlertDialog(heading=heading, body=body)
    box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    box.add_css_class("boxed-list")
    entry = Adw.EntryRow(title="Start options (optional)", text=args, activates_default=True)
    box.append(entry)
    dlg.set_extra_child(box)
    dlg.add_response("cancel", "Cancel")
    dlg.add_response("ok", ok)
    dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dlg.set_default_response("ok")
    dlg.set_close_response("cancel")
    dlg.connect("response", lambda _d, r: r == "ok" and done(entry.get_text()))
    dlg.present(parent)


class AddProgramDialog(Adw.Dialog):
    """Pick a program from the sim's Windows setup for MSFS to start with it."""

    def __init__(self, win):
        super().__init__(title="Add Side Program", content_width=620, content_height=560)
        self.win = win
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        other = Adw.PreferencesGroup(
            description="A Linux program (such as an AppImage) can be listed too. MSFS can't start it "
                        "itself, so you start it with Launch.")
        for title, choose in (("Choose a Windows Program…", self._choose),
                              ("Choose a Linux Program…", self._choose_linux)):
            pick = Adw.ButtonRow(title=title, start_icon_name="document-open-symbolic")
            pick.connect("activated", choose)
            pick.set_sensitive(choose == self._choose_linux or companions.drive_c() is not None)
            other.add(pick)
        page.add(other)
        grp = Adw.PreferencesGroup(
            title="Installed in the sim's Windows setup",
            description="Install a program there first with Run Windows Installer…. MSFS starts the ones on "
                        "its list each time it starts.")
        try:
            found = companions.suggestions()
        except core.InstallError:       # unreadable exe.xml: Linux programs can still be added
            found = []
        for name, path in found:
            row = Adw.ActionRow(title=GLib.markup_escape_text(name), title_lines=1, subtitle_lines=1,
                                subtitle=GLib.markup_escape_text(companions.to_windows(path)))
            b = Gtk.Button(label="Add", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_, n=name, p=path: self._add(n, p))
            row.add_suffix(b)
            grp.add(row)
        if not found:
            grp.add(Adw.ActionRow(title="No programs found", subtitle="Use Choose a Windows Program… above"))
        page.add(grp)
        tv.set_content(page)
        self.set_child(tv)

    def _add(self, name, path):
        suggested = companions.default_args(path)

        def add(args):
            if self.win._program_change(lambda: companions.add(name, path, args),
                                        f"{name} will start with MSFS") is False:
                self.close()

        ask_start_options(self, f"Add {name}?", "Add", suggested, suggested, add)

    def _choose_linux(self, *_):
        dlg = Gtk.FileDialog(title="Choose a Linux program", modal=True)
        downloads = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if downloads:
            dlg.set_initial_folder(Gio.File.new_for_path(downloads))

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            if not path:
                return
            added = []
            self.win._program_change(lambda: added.append(companions.add_linux(path)), sim_list=False)
            if added:
                self.win.toast(f"Added {added[0]}: start it with Launch")
                self.close()

        dlg.open(self.win, None, done)

    def _choose(self, *_):
        dlg = Gtk.FileDialog(title="Choose a program in the sim's Windows setup", modal=True)
        c = companions.drive_c()
        if c:
            dlg.set_initial_folder(Gio.File.new_for_path(c))
        f = Gtk.FileFilter(name="Programs (.exe)")
        f.add_pattern("*.exe")
        f.add_pattern("*.EXE")
        store_ = Gio.ListStore.new(Gtk.FileFilter)
        store_.append(f)
        dlg.set_filters(store_)

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            if path:
                self._add(os.path.splitext(os.path.basename(path))[0], path)
        dlg.open(self.win, None, done)


class HelpDialog(Adw.Dialog):
    """The manual-install guide, a page per section, with this PC's own folder paths first."""

    def __init__(self, win):
        super().__init__(title="Help", content_width=940, content_height=680)
        self.win = win
        try:
            title, intro, sections = helpdoc.load()
        except OSError:
            title, intro, sections = "Help", [("p", "The help text wasn't found.")], []
        self.pages = []                     # (sidebar label, is sub-entry, widget builder)
        self.pages.append(("On this PC", False, self._this_pc))
        self.pages.append(("Overview", False, lambda: self._page(title, intro)))
        for name, blocks in sections:
            subs = [i for i, (k, _) in enumerate(blocks) if k == "h"]
            if not subs:
                self.pages.append((name, False, lambda n=name, b=blocks: self._page(n, b)))
                continue
            head = blocks[:subs[0]]
            first = len(self.pages) + 1
            labels = [html.unescape(re.sub(r"<[^>]+>", "", blocks[a][1])) for a in subs]
            self.pages.append((name, False, lambda n=name, b=head, f=first, ls=labels:
                               self._page(n, b, [(f + k, x) for k, x in enumerate(ls)])))
            for a, z in zip(subs, subs[1:] + [len(blocks)]):
                label = re.sub(r"<[^>]+>", "", blocks[a][1])
                label = html.unescape(label)
                self.pages.append((label, True, lambda n=label, b=blocks[a + 1:z]: self._page(n, b)))

        split = Adw.NavigationSplitView(min_sidebar_width=230, max_sidebar_width=280)
        side = Adw.ToolbarView()
        side.add_top_bar(Adw.HeaderBar(show_title=False))
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("navigation-sidebar")
        for label, sub, _ in self.pages:
            lab = Gtk.Label(label=label, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                            width_chars=22 if sub else 24, max_width_chars=22 if sub else 24,
                            margin_top=3, margin_bottom=3)
            if sub:
                lab.add_css_class("help-sub")
                lab.add_css_class("dim-label")
            self.listbox.append(lab)
        self.listbox.connect("row-selected", self._on_row)
        side.set_content(Gtk.ScrolledWindow(child=self.listbox, vexpand=True))
        split.set_sidebar(Adw.NavigationPage(title="Help", child=side))
        self.content = Adw.ToolbarView()
        self.content_header = Adw.HeaderBar()
        self.content.add_top_bar(self.content_header)
        self.content_page = Adw.NavigationPage(title="Installing add-ons by hand", child=self.content)
        split.set_content(self.content_page)
        self.set_child(split)
        self.listbox.select_row(self.listbox.get_row_at_index(0))

    def _on_row(self, _lb, row):
        if row is None:
            return
        label, _sub, build = self.pages[row.get_index()]
        self.content_page.set_title(label)
        self.content.set_content(Gtk.ScrolledWindow(child=Adw.Clamp(child=build(), maximum_size=720),
                                                    vexpand=True))

    def _box(self):
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_start=18, margin_end=18,
                       css_classes=["help-page"])

    def _label(self, markup, css=None):
        lab = Gtk.Label(xalign=0, wrap=True, selectable=True, use_markup=True)
        lab.set_markup(markup)
        if css:
            lab.add_css_class(css)
        return lab

    def _code(self, text):
        frame = Gtk.Box(spacing=6, css_classes=["card"])
        shown = re.sub(r"([/\\])", "\\1\u200b", text)    # let long paths wrap after a folder name
        lab = Gtk.Label(label=shown, xalign=0, selectable=True, wrap=True, hexpand=True,
                        wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["help-code"])
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_insert_hyphens_new(False))
        lab.set_attributes(attrs)
        frame.append(lab)
        copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy", valign=Gtk.Align.START,
                          margin_top=6, margin_end=6, css_classes=["flat"])
        copy.connect("clicked", lambda *_: (self.get_clipboard().set(text), self.win.toast("Copied")))
        frame.append(copy)
        return frame

    def _page(self, title, blocks, contents=()):
        box = self._box()
        box.append(self._label(GLib.markup_escape_text(title), "title-2"))
        if contents:                        # a section split into pages: what's in it
            if not blocks:
                box.append(self._label("Pick the kind of add-on you're installing:"))
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"], margin_top=6)
            for index, label in contents:
                row = Adw.ActionRow(title=GLib.markup_escape_text(label), activatable=True)
                row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
                row.connect("activated", lambda _r, i=index: self.listbox.select_row(
                    self.listbox.get_row_at_index(i)))
                lb.append(row)
            box.append(lb)
        for kind, val in blocks:
            if kind == "h":
                box.append(self._label(val, "title-4"))
            elif kind == "p":
                box.append(self._label(val))
            elif kind == "code":
                box.append(self._code(val))
            elif kind == "li":
                marker, markup, depth = val
                row = Gtk.Box(spacing=8, margin_start=6 + 18 * depth)
                m = Gtk.Label(label=marker, xalign=1, yalign=0, width_chars=2)
                m.add_css_class("dim-label")
                row.append(m)
                body = self._label(markup)
                body.set_hexpand(True)
                row.append(body)
                box.append(row)
        return box

    def _this_pc(self):
        box = self._box()
        box.append(self._label("On this PC", "title-2"))
        box.append(self._label("The folders this app found for Microsoft Flight Simulator 2024 here. "
                               "The rest of this guide explains them."))
        community = core.community_path()
        prefix = core.find_prefix()
        if community:
            box.append(self._label("<b>Community folder</b>"))
            box.append(self._code(community))
            win_path = core.windows_path(community, prefix) if prefix else ""
            if win_path:
                box.append(self._label("<b>The same folder, as Windows installers see it</b>"))
                box.append(self._code(win_path))
            box.append(self._label("<b>2024-only add-ons folder</b>"
                                   + ("" if os.path.isdir(core.community2024_path()) else " (not there yet)")))
            box.append(self._code(core.community2024_path()))
        else:
            box.append(self._label("<b>The Community folder wasn't found.</b> Start the sim once from Steam, "
                                   "or choose the folder in Preferences."))
        if prefix:
            box.append(self._label("<b>Run a Windows installer in the sim's prefix</b> "
                                   "(or use the arrow next to <b>Install…</b> → <b>Run Windows Installer…</b>)"))
            box.append(self._code(f"protontricks-launch --appid {core.STEAM_APPID} ~/Downloads/Setup.exe"))
        return box


class InstallerDialog(InstallDialog):
    """Runs a Windows installer in the MSFS prefix and shows what it prints."""

    def __init__(self, win, source, how):
        self.source, self.how = source, how
        self.prefix = core.find_prefix()
        super().__init__(win, [])
        self.set_title("Windows Installer")

    def _run(self):
        name = os.path.basename(self.source)
        if not self.prefix:
            self.log("✘ The MSFS 2024 Proton prefix wasn't found. Start the sim once from Steam first.")
            self.failed.append(name)
            GLib.idle_add(self._finished)
            return
        self.log(f"── {name}")
        try:
            self.progress(None)
            found = installers.stage(self.source, self.prefix)
        except (core.InstallError, OSError) as e:
            self.log(f"✘ {e}")
            self.failed.append(name)
            GLib.idle_add(self._finished)
            return
        if len(found) == 1:
            threading.Thread(target=self._run_exe, args=(found[0],), daemon=True).start()
        else:
            GLib.idle_add(self._choose, found)

    def _choose(self, found):
        names = [os.path.relpath(p, os.path.dirname(found[0])) for p in found]
        dlg = Adw.AlertDialog(heading="Which installer?",
                              body="This file contains more than one installer. Choose the one to run.")
        drop = Gtk.DropDown.new_from_strings(names)
        dlg.set_extra_child(drop)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("run", "Run")
        dlg.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp == "run":
                exe = found[drop.get_selected()]
                threading.Thread(target=self._run_exe, args=(exe,), daemon=True).start()
            else:
                installers.cleanup(self.prefix)
                self.log("Cancelled.")
                self._finished()
        dlg.connect("response", on_resp)
        dlg.present(self)
        return False

    def _run_exe(self, exe):
        name = os.path.basename(exe)
        where = core.windows_path(core.community_path(), self.prefix)
        self.log(f"Starting {name}. Its own window opens in a moment: follow it there.")
        if where:
            self.log(f"If it asks where MSFS 2024's Community folder is:\n  {where}")
        self.log("")
        try:
            proc = installers.start(exe, self.prefix, self.how)
            for line in proc.stdout:
                line = line.rstrip()
                if line and not line.startswith(("wine: ", "fsync:", "esync:", "pressure-vessel")):
                    self.log(line[:300])
            rc = proc.wait()
            if rc == 0:
                self.log("✔ The installer finished.")
                self.ok.append(name)
            else:
                self.log(f"• The installer closed with code {rc}. If you cancelled it, that's expected.")
                self.failed.append(name)
        except (core.InstallError, OSError) as e:
            self.log(f"✘ {e}")
            self.failed.append(name)
        finally:
            installers.cleanup(self.prefix)
        GLib.idle_add(self._finished)

    def _finished(self):
        self._stop_pulse()
        self.bar.set_fraction(1.0)
        self.spinner.set_visible(False)
        self.close_btn.set_sensitive(True)
        self.set_can_close(True)
        self.set_title("Installer finished" if self.ok else "Installer closed")
        self.win.refresh()
        if self.ok:
            self.win.toast("Installer finished. Anything it added to Community is listed now.")
        return False


class PictureDialog(Adw.Dialog):
    """Choose the picture a livery shows, in the app and in MSFS's livery picker."""
    PREVIEW_W, PREVIEW_H = 720, 344
    CHOICE_W, CHOICE_H = 200, 96

    def __init__(self, win, lv):
        super().__init__(title=f"Picture for {lv.name}", content_width=820, content_height=720)
        self.win, self.lv, self.selected = win, lv, None
        # preview in the shape of the biggest picture MSFS shows for it
        sized = [sz for _, sz, _ in pictures.thumbnail_targets(lv) if sz[0] and sz[1]]
        if sized:
            w, h = max(sized, key=lambda sz: sz[0] * sz[1])
            self.PREVIEW_H = round(self.PREVIEW_W * h / w)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=6, margin_bottom=12,
                      margin_start=18, margin_end=18)
        kind = getattr(lv, "kind", "livery")
        cap = Gtk.Label(label={"aircraft": "How it looks in MSFS's aircraft selection",
                               "package": "How it looks in the add-on list and MSFS's Content Manager"}.get(
                                   kind, "How it looks in the MSFS livery picker"), xalign=0)
        cap.add_css_class("heading")
        box.append(cap)
        self.preview = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True,
                                   height_request=self.PREVIEW_H * 0.85)
        self.preview.add_css_class("preview-frame")
        self.preview.add_css_class("card")
        box.append(Adw.Clamp(child=self.preview, maximum_size=self.PREVIEW_W))
        self.note = Gtk.Label(xalign=0, wrap=True)
        self.note.add_css_class("dim-label")
        box.append(self.note)
        lbl = Gtk.Label(label="Choices", xalign=0, margin_top=6)
        lbl.add_css_class("heading")
        box.append(lbl)
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.SINGLE, homogeneous=True,
                                max_children_per_line=4, min_children_per_line=2, column_spacing=8,
                                row_spacing=8, valign=Gtk.Align.START)
        self.flow.connect("child-activated", self._on_pick)
        self.empty_hint = Gtk.Label(wrap=True, xalign=0, visible=False,
                                    label="No pictures came with this. Use Your Own Image… to pick one: a "
                                          "screenshot from the sim works well. Restore Original undoes it.")
        self.empty_hint.add_css_class("dim-label")
        box.append(self.empty_hint)
        box.append(Gtk.ScrolledWindow(child=self.flow, vexpand=True, min_content_height=200))
        view.set_content(box)

        bottom = Gtk.Box(spacing=8, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        own = Gtk.Button(label="Use Your Own Image…")
        own.connect("clicked", self._on_own)
        bottom.append(own)
        self.restore_btn = Gtk.Button(label="Restore Original", visible=pictures.has_custom(lv))
        self.restore_btn.connect("clicked", self._on_restore)
        bottom.append(self.restore_btn)
        bottom.append(Gtk.Box(hexpand=True))
        self.apply_btn = Gtk.Button(label="Apply", sensitive=False)
        self.apply_btn.add_css_class("suggested-action")
        self.apply_btn.connect("clicked", self._on_apply)
        bottom.append(self.apply_btn)
        view.add_bottom_bar(bottom)
        self.set_child(view)
        self._load_choices()

    def _load_choices(self, select=None):
        def work():
            items = pictures.choices(self.lv)
            GLib.idle_add(self._show_choices, items, select)
        threading.Thread(target=work, daemon=True).start()

    def _show_choices(self, items, select):
        while (child := self.flow.get_first_child()) is not None:
            self.flow.remove(child)
        target = None
        for path, label in items:
            b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            b.add_css_class("choice")
            pic = placeholder_picture(self.CHOICE_W, self.CHOICE_H)
            THUMBS.get(path, self.CHOICE_W, self.CHOICE_H, pic)
            b.append(Adw.Clamp(child=pic, maximum_size=self.CHOICE_W, tightening_threshold=self.CHOICE_W))
            l = Gtk.Label(label=label, ellipsize=Pango.EllipsizeMode.END)
            l.add_css_class("caption")
            b.append(l)
            child = Gtk.FlowBoxChild(child=b)
            child.path = path
            self.flow.append(child)
            if (select and path == select) or (not select and target is None):
                target = child
        if target is not None:
            self.flow.select_child(target)
            self._on_pick(self.flow, target)
        self.empty_hint.set_visible(not items)
        return False

    def _on_pick(self, _flow, child):
        self.selected = child.path
        self.apply_btn.set_sensitive(label_is_change(child.path, self.lv))
        note = pictures.crop_note(child.path, self.PREVIEW_W, self.PREVIEW_H)
        self.note.set_label(note or "Fits the picker with little or no cropping.")

        def work(path=child.path):
            try:
                pb = pictures.fill(path, self.PREVIEW_W, self.PREVIEW_H)
            except Exception:
                pb = None
            GLib.idle_add(lambda: (self.preview.set_paintable(Gdk.Texture.new_for_pixbuf(pb)) if pb and
                                   self.selected == path else None, False)[1])
        threading.Thread(target=work, daemon=True).start()

    def _on_own(self, *_):
        dlg = Gtk.FileDialog(title="Choose an image", modal=True)
        f = Gtk.FileFilter(name="Images (PNG, JPG)")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.PNG", "*.JPG", "*.JPEG"):
            f.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        dlg.set_default_filter(f)
        pics_dir = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        if pics_dir:
            dlg.set_initial_folder(Gio.File.new_for_path(pics_dir))

        def done(d, res):
            try:
                path = d.open_finish(res).get_path()
            except GLib.Error:
                return
            try:
                copy = pictures.add_own_image(self.lv, path)
            except core.InstallError as e:
                self.win.toast(str(e))
                return
            self._load_choices(select=copy)
        dlg.open(self.win, None, done)

    def _busy(self, on):
        self.apply_btn.set_sensitive(not on)
        self.restore_btn.set_sensitive(not on)

    def _after(self, msg):
        THUMBS.forget(self.lv.thumbnail)
        for path, _, _ in pictures.thumbnail_targets(self.lv):
            THUMBS.forget(path)
        self.win.refresh()
        self.win.toast(msg)
        self.close()
        return False

    def _on_apply(self, *_):
        if not self.selected:
            return
        if core.sim_running():
            self.win.toast("Close MSFS first, so it doesn't keep the old picture")
            return
        self._busy(True)
        path = self.selected

        def work():
            try:
                pictures.apply(self.lv, path)
                GLib.idle_add(self._after, "Picture changed. MSFS shows it next time it starts.")
            except (core.InstallError, OSError, GLib.Error) as e:
                GLib.idle_add(lambda: (self.win.toast(f"Couldn't change the picture: {e}"), self._busy(False), False)[2])
        threading.Thread(target=work, daemon=True).start()

    def _on_restore(self, *_):
        self._busy(True)

        def work():
            try:
                pictures.restore(self.lv)
                GLib.idle_add(self._after, "Original picture restored")
            except (core.InstallError, OSError) as e:
                GLib.idle_add(lambda: (self.win.toast(f"Couldn't restore: {e}"), self._busy(False), False)[2])
        threading.Thread(target=work, daemon=True).start()


def label_is_change(path, lv):
    """Applying the picture that's already shown changes nothing."""
    return bool(path) and path != lv.thumbnail


# ------------------------------------------------------------------ application

class App(Adw.Application):
    def __init__(self, screenshot=None, page=None):
        flags = Gio.ApplicationFlags.HANDLES_OPEN
        if screenshot:   # test runs must never talk to (or close) a copy the user has open
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.screenshot, self.page = screenshot, page
        self.pending = []

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.set_accels_for_action("win.preferences", ["<Control>comma"])
        self.set_accels_for_action("win.help", ["F1"])
        self.set_accels_for_action("win.refresh", ["F5", "<Control>r"])
        css = Gtk.CssProvider()
        css.load_from_data(CSS, -1)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        icons = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "icons")
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(icons)

    def do_activate(self):
        if not self.props.active_window and core.community_path():
            threading.Thread(target=core.finish_leftover_removals, daemon=True).start()
        win = self.props.active_window or Window(self)
        win.present()
        if self.page == "maddog":         # the old Maddog X tab: its liveries
            win.stack.set_visible_child_name("all")
            win.select_livery_filter(core.MADDOG_AIRCRAFT)
        elif self.page:
            win.stack.set_visible_child_name(self.page)
        if os.environ.get("MLM_INSTALL_MENU"):  # screenshot testing: open the Install dropdown
            GLib.timeout_add(1200, lambda: (win.install_button.popup(), False)[1])
        if os.environ.get("MLM_VARIANT"):  # screenshot testing: a Maddog variant filter
            win.select_livery_filter(f"{core.MADDOG_AIRCRAFT}|{os.environ['MLM_VARIANT']}")
        if os.environ.get("MLM_PREFS"):  # screenshot testing
            win.show_preferences()
        if os.environ.get("MLM_MADDOG_SETTINGS"):  # screenshot testing
            win.show_maddog_settings()
        if os.environ.get("MLM_SCROLL_TO"):  # screenshot testing: scroll the visible page
            def scroll():
                page = win.stack.get_visible_child()
                sw = page.get_last_child() if isinstance(page, Gtk.Box) else None
                if isinstance(sw, Gtk.ScrolledWindow):
                    sw.get_vadjustment().set_value(float(os.environ["MLM_SCROLL_TO"]))
                return False
            GLib.timeout_add(1200, scroll)
        if os.environ.get("MLM_HELP"):  # screenshot testing: open Help at a page
            dlg = HelpDialog(win)
            dlg.present(win)
            dlg.listbox.select_row(dlg.listbox.get_row_at_index(int(os.environ["MLM_HELP"])))
        if os.environ.get("MLM_ADDON_FILTER"):  # screenshot testing: an Add-ons filter
            win.addon_filter = os.environ["MLM_ADDON_FILTER"]
            win._fill_addons()
        if os.environ.get("MLM_KEEP"):  # screenshot testing: Keep This One on a conflict (scratch sims only)
            want = os.environ["MLM_KEEP"]
            for c in win.conflicts:
                keep = next((x for x in c.packages + c.store if getattr(x, "name", "") == want
                             or getattr(x, "id", "") == want), None)
                if keep is not None:
                    win.keep_airport(c, keep)
                    break
        if os.environ.get("MLM_ADD_PROGRAM"):  # screenshot testing
            AddProgramDialog(win).present(win)
        if os.environ.get("MLM_PROGRAM_OPTIONS"):  # screenshot testing: start options for an .exe
            exe = os.environ["MLM_PROGRAM_OPTIONS"]
            suggested = companions.default_args(exe)
            ask_start_options(win, f"Add {os.path.splitext(os.path.basename(exe))[0]}?", "Add",
                              suggested, suggested, lambda _args: None)
        if os.environ.get("MLM_BACK_UP"):  # screenshot testing: a path saves a backup there
            dlg = BackupDialog(win)
            dlg.present(win)
            if os.environ["MLM_BACK_UP"].startswith("/"):
                GLib.timeout_add(1200, lambda: (dlg.save(os.environ["MLM_BACK_UP"]), False)[1])
        if os.environ.get("MLM_RESTORE"):  # screenshot testing: the dialog, for a backup's path its contents
            path = os.environ["MLM_RESTORE"]
            dlg = RestoreDialog(win, path if path.startswith("/") else None)
            dlg.present(win)
            if os.environ.get("MLM_RESTORE_NOW"):  # "ask" (confirmation) or, on a scratch sim, "go"
                go = os.environ["MLM_RESTORE_NOW"] == "go"
                GLib.timeout_add(1500, lambda: (dlg.restore(dlg.chosen()) if go else dlg.confirm(), False)[1])
        if os.environ.get("MLM_RENAME"):  # screenshot testing: rename dialog for a package
            win.rename(names.for_package(next(p for p in win.packages if p.name == os.environ["MLM_RENAME"])))
        if os.environ.get("MLM_JUMP"):  # screenshot testing: jump from Storage to a package
            GLib.timeout_add(1500, lambda: (win.jump_to_package(os.environ["MLM_JUMP"]), False)[1])
        if os.environ.get("MLM_SEARCH"):  # screenshot testing: type into every tab's search
            for e in (win.all_search, win.aircraft_search, win.addon_search, win.storage_search):
                e.set_text(os.environ["MLM_SEARCH"])
        if os.environ.get("MLM_AIRCRAFT_PICTURE"):  # screenshot testing
            win.change_aircraft_picture(next(p for p in win.packages if p.name == os.environ["MLM_AIRCRAFT_PICTURE"]))
        if os.environ.get("MLM_PICTURE"):  # screenshot testing
            lv = next(lv for lv in win.liveries if lv.registration == os.environ["MLM_PICTURE"])
            win.change_picture(lv)
        if os.environ.get("MLM_REMOVE_DIALOG"):  # screenshot testing
            p = next(p for p in win.packages if p.name == os.environ["MLM_REMOVE_DIALOG"])
            win.confirm_remove_addon(p)
        if os.environ.get("MLM_AIRCRAFT"):  # screenshot testing
            win.select_livery_filter(os.environ["MLM_AIRCRAFT"])
        if self.pending:
            win.install(self.pending)
            self.pending = []
        if self.screenshot:
            GLib.timeout_add(int(os.environ.get("MLM_SHOT_DELAY_MS", "2500")), self._shoot, win)

    def do_open(self, files, _n, _hint):
        self.pending = [f.get_path() for f in files if f.get_path()]
        self.do_activate()

    def _shoot(self, win):
        paintable = Gtk.WidgetPaintable.new(win)
        w, h = win.get_width(), win.get_height()
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node:
            tex = win.get_renderer().render_texture(node, None)
            tex.save_to_png(self.screenshot)
            print("screenshot:", self.screenshot)
        self.quit()
        return False


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    shot = page = None
    if "--screenshot" in argv:
        i = argv.index("--screenshot")
        shot = argv[i + 1]
        del argv[i:i + 2]
    if "--page" in argv:
        i = argv.index("--page")
        page = argv[i + 1]
        del argv[i:i + 2]
    return App(screenshot=shot, page=page).run(argv)
