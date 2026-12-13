"""GTK4 / libadwaita desktop app."""
import os
import sys
import threading
import traceback

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __version__, core  # noqa: E402

APP_ID = "io.github.JonathanClark_AGASD.MSFSModManager"
PROJECT_URL = "https://github.com/JonathanClark-AGASD/MSFSModManager"
THUMB_W, THUMB_H = 320, 180
ROW_THUMB_W, ROW_THUMB_H = 112, 63

CSS = b"""
.livery-card { padding: 0; }
.livery-card picture { border-radius: 12px 12px 0 0; }
.livery-card .card-text { padding: 10px 12px 12px 12px; }
.tag { font-size: 0.8em; font-weight: bold; padding: 1px 8px; border-radius: 99px;
        background: alpha(@accent_bg_color, 0.18); color: @accent_color; }
.tag.builtin { background: alpha(@window_fg_color, 0.10); color: alpha(@window_fg_color, 0.75); }
.tag.legacy { background: alpha(@warning_bg_color, 0.25); color: @warning_color; }
.row-thumb { border-radius: 6px; }
.drop-hint { border: 2px dashed alpha(@accent_color, 0.6); border-radius: 18px;
             background: alpha(@accent_bg_color, 0.08); }
.log-view { font-family: monospace; font-size: 0.9em; }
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
        add = Gtk.Button(label="Install…", tooltip_text="Install liveries and add-ons from downloads (.zip, .rar, .7z)")
        add.add_css_class("suggested-action")
        add.connect("clicked", self.on_add)
        hb.pack_start(add)
        menu = Gio.Menu()
        menu.append("Refresh", "win.refresh")
        menu.append("Preferences", "win.preferences")
        menu.append("Open Community Folder", "win.open-community")
        menu.append("About MSFS 24 Mod Manager", "win.about")
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda *_: self.refresh())
        hb.pack_end(refresh)

        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        hb.set_title_widget(switcher)
        view.add_top_bar(hb)

        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self.on_banner)
        view.add_top_bar(self.banner)

        self.stack.add_titled_with_icon(self._build_maddog_page(), "maddog", "Maddog X", "mlm-airplane-symbolic")
        self.stack.add_titled_with_icon(self._build_all_page(), "all", "All Liveries", "mlm-list-symbolic")
        self.stack.add_titled_with_icon(self._build_addons_page(), "addons", "Add-ons", "mlm-addon-symbolic")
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
                         ("preferences", lambda *_: self.show_preferences())):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        drop.connect("enter", lambda *_: (self.stack.add_css_class("drop-hint"), Gdk.DragAction.COPY)[1])
        drop.connect("leave", lambda *_: self.stack.remove_css_class("drop-hint"))
        self.add_controller(drop)

        self.refresh()

    # ---------------- pages

    def _build_maddog_page(self):
        self.maddog_stack = Gtk.Stack()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        self.variant_group = Adw.ToggleGroup()
        for key, label in (("all", "All"), ("MD82", "MD-82"), ("MD83", "MD-83"), ("MD88", "MD-88")):
            self.variant_group.add(Adw.Toggle(name=key, label=label))
        self.variant_group.set_active_name("all")
        self.variant_group.connect("notify::active-name", self.on_variant)
        bar.append(self.variant_group)
        self.maddog_count = Gtk.Label(hexpand=True, xalign=1)
        self.maddog_count.add_css_class("dim-label")
        bar.append(self.maddog_count)
        settings = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Maddog X settings (sound, lights, crew)")
        settings.add_css_class("flat")
        settings.connect("clicked", lambda *_: self.show_maddog_settings())
        bar.append(settings)
        box.append(bar)

        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                max_children_per_line=6, min_children_per_line=1,
                                column_spacing=18, row_spacing=18, valign=Gtk.Align.START,
                                margin_top=6, margin_bottom=24, margin_start=18, margin_end=18)
        self.flow.set_filter_func(self._flow_filter)
        box.append(Gtk.ScrolledWindow(child=self.flow, vexpand=True))
        self.maddog_stack.add_named(box, "list")

        missing = Adw.StatusPage(icon_name="mlm-airplane-symbolic", title="Fly the Maddog X not found",
                                 description="Install the aircraft with Leonardo's installer first. "
                                             "Its package (lsh-maddogx-aircraft) wasn't found in your Community folder.")
        self.maddog_stack.add_named(missing, "missing")
        empty = Adw.StatusPage(icon_name="folder-download-symbolic", title="No Maddog liveries yet",
                               description="Drop a livery download here, or use Install…")
        self.maddog_stack.add_named(empty, "empty")
        return self.maddog_stack

    def _build_all_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        # one tab per aircraft; scrolls sideways if there are many
        self.aircraft_filter = "all"
        self.aircraft_bar = Gtk.Box(margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        bar_scroll = Gtk.ScrolledWindow(child=self.aircraft_bar, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                        hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, propagate_natural_height=True)
        page.append(bar_scroll)
        self.all_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                               margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
        clamp = Adw.Clamp(child=self.all_box, maximum_size=960)
        page.append(Gtk.ScrolledWindow(child=clamp, vexpand=True))
        return page

    def _fill_aircraft_bar(self, groups):
        while (child := self.aircraft_bar.get_first_child()) is not None:
            self.aircraft_bar.remove(child)
        if self.aircraft_filter != "all" and self.aircraft_filter not in groups:
            self.aircraft_filter = "all"
        tg = Adw.ToggleGroup()
        total = sum(len(v) for v in groups.values())
        tg.add(Adw.Toggle(name="all", label=f"All  {total}"))
        for ac, items in groups.items():
            tg.add(Adw.Toggle(name=ac, label=f"{core.short_aircraft(ac)}  {len(items)}",
                              tooltip=core.pretty_aircraft(ac)))
        tg.set_active_name(self.aircraft_filter)
        tg.connect("notify::active-name", self.on_aircraft_filter)
        self.aircraft_bar.append(tg)

    def on_aircraft_filter(self, tg, *_):
        self.aircraft_filter = tg.get_active_name() or "all"
        for grp in self._groups:
            grp.set_visible(self.aircraft_filter in ("all", grp.aircraft))

    # ---------------- data

    def refresh(self):
        found = bool(core.community_path(refresh=True))
        self.outer.set_visible_child_name("app" if found else "setup")
        self.liveries = core.scan()
        self.packages = core.scan_packages()
        self._fill_maddog()
        self._fill_all()
        self._fill_addons()
        self._update_banner()

    def _update_banner(self):
        legacy = [lv for lv in self.liveries if lv.is_maddog and lv.legacy]
        self._legacy = legacy
        if legacy:
            self.banner.set_title(f"{plural(len(legacy), 'Maddog livery', 'Maddog liveries')} "
                                  "in the old 2020 format won't load in the 2024 Maddog")
            self.banner.set_button_label("Convert")
            self.banner.set_revealed(True)
        elif core.sim_running():
            self.banner.set_title("MSFS is running: changes show up after you restart the sim")
            self.banner.set_button_label(None)
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

    def _fill_maddog(self):
        if not core.maddog_installed():
            self.maddog_stack.set_visible_child_name("missing")
            return
        while (child := self.flow.get_first_child()) is not None:
            self.flow.remove(child)
        items = sorted((lv for lv in self.liveries if lv.is_maddog),
                       key=lambda lv: (not lv.builtin, lv.legacy is False and 0, lv.name.lower()))
        for lv in items:
            self.flow.append(self._card(lv))
        self.flow.invalidate_filter()
        self._update_count()
        self.maddog_stack.set_visible_child_name("list" if items else "empty")

    def _update_count(self):
        shown = [lv for lv in self.liveries if lv.is_maddog and self._variant_match(lv)]
        self.maddog_count.set_label(plural(len(shown)))

    def _variant_match(self, lv):
        return self.variant == "all" or lv.variant in ("", self.variant)

    def _flow_filter(self, child):
        lv = getattr(child.get_child(), "livery", None)
        return lv is None or self._variant_match(lv)

    def _card(self, lv):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=THUMB_W, halign=Gtk.Align.CENTER)
        card.add_css_class("card")
        card.add_css_class("livery-card")
        card.livery = lv
        over = Gtk.Overlay()
        pic = placeholder_picture(THUMB_W, THUMB_H)
        THUMBS.get(lv.thumbnail, THUMB_W, THUMB_H, pic)
        # a Picture's natural width is its image's; clamp it so cards sit in a grid
        over.set_child(Adw.Clamp(child=pic, maximum_size=THUMB_W, tightening_threshold=THUMB_W))
        if not lv.builtin:
            btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove livery",
                             halign=Gtk.Align.END, valign=Gtk.Align.START, margin_top=8, margin_end=8)
            btn.add_css_class("circular")
            btn.add_css_class("osd")
            btn.connect("clicked", lambda *_: self.confirm_remove(lv))
            over.add_overlay(btn)
        card.append(over)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text.add_css_class("card-text")
        title = Gtk.Label(label=lv.name, xalign=0, ellipsize=Pango.EllipsizeMode.END, tooltip_text=lv.name)
        title.add_css_class("heading")
        text.append(title)
        row = Gtk.Box(spacing=6)
        sub = Gtk.Label(label=describe(lv), xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        sub.add_css_class("dim-label")
        row.append(sub)
        if lv.legacy:
            row.append(pill("2020 format", "legacy"))
        if lv.builtin:
            row.append(pill("Included", "builtin"))
        row.append(pill(core.VARIANT_LABEL.get(lv.variant, "") if lv.variant else "All"))
        text.append(row)
        card.append(text)
        return card

    def _fill_all(self):
        while (child := self.all_box.get_first_child()) is not None:
            self.all_box.remove(child)
        groups = core.group_by_aircraft(self.liveries)
        self._groups = []
        self._fill_aircraft_bar(groups)
        if not groups:
            self.all_box.append(Adw.StatusPage(icon_name="folder-download-symbolic", title="No liveries found",
                                               description="Drop a livery download here, or use Install…"))
            return
        for ac, items in groups.items():
            grp = Adw.PreferencesGroup(title=GLib.markup_escape_text(core.pretty_aircraft(ac)),
                                       description=plural(len(items)))
            for lv in sorted(items, key=lambda x: (not x.builtin, x.name.lower())):
                grp.add(self._row(lv))
            grp.aircraft = ac
            grp.set_visible(self.aircraft_filter in ("all", ac))
            self._groups.append(grp)
            self.all_box.append(grp)

    def _row(self, lv):
        row = Adw.ActionRow(title=GLib.markup_escape_text(lv.name),
                            subtitle=GLib.markup_escape_text(f"{describe(lv)}  —  {lv.package}"),
                            subtitle_lines=1, title_lines=1)
        pic = placeholder_picture(ROW_THUMB_W, ROW_THUMB_H, "row-thumb")
        pic.set_valign(Gtk.Align.CENTER)
        pic.set_margin_top(6)
        pic.set_margin_bottom(6)
        THUMBS.get(lv.thumbnail, ROW_THUMB_W, ROW_THUMB_H, pic)
        row.add_prefix(Adw.Clamp(child=pic, maximum_size=ROW_THUMB_W, tightening_threshold=ROW_THUMB_W))
        if lv.is_maddog and lv.variant:
            row.add_suffix(pill(core.VARIANT_LABEL[lv.variant]))
        if lv.is_maddog and lv.legacy:
            row.add_suffix(pill("2020 format", "legacy"))
        if lv.builtin:
            row.add_suffix(pill("Included", "builtin"))
        else:
            btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove livery", valign=Gtk.Align.CENTER)
            btn.add_css_class("flat")
            btn.connect("clicked", lambda *_: self.confirm_remove(lv))
            row.add_suffix(btn)
        return row

    # ---------------- add-ons page

    CATEGORY_ICONS = {"Aircraft": "mlm-airplane-symbolic", "Liveries": "mlm-applications-graphics-symbolic",
                      "Scenery": "mlm-mark-location-symbolic", "Utilities & Mods": "mlm-applications-utilities-symbolic"}

    def _build_addons_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.addon_filter = "all"
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18)
        self.addon_bar = Gtk.Box()
        bar.append(self.addon_bar)
        self.profile_btn = Gtk.MenuButton(label="Profiles", tooltip_text="Saved sets of add-ons to switch on and off together",
                                          always_show_arrow=True)
        bar.append(self.profile_btn)
        act = Gio.SimpleAction.new("apply-profile", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.apply_profile(v.get_string()))
        self.add_action(act)
        act = Gio.SimpleAction.new("delete-profile", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.delete_profile(v.get_string()))
        self.add_action(act)
        act = Gio.SimpleAction.new("save-profile", None)
        act.connect("activate", lambda *_: self.save_profile())
        self.add_action(act)
        self.addon_search = Gtk.SearchEntry(placeholder_text="Search add-ons", hexpand=True, halign=Gtk.Align.END,
                                            width_chars=24)
        self.addon_search.connect("search-changed", lambda *_: self._apply_addon_filter())
        bar.append(self.addon_search)
        page.append(bar)
        self.addon_status = Gtk.Label(xalign=0, margin_start=18, margin_bottom=2)
        self.addon_status.add_css_class("dim-label")
        self.addon_status.add_css_class("caption")
        page.append(self.addon_status)
        self.addon_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                 margin_top=6, margin_bottom=24, margin_start=12, margin_end=12)
        page.append(Gtk.ScrolledWindow(child=Adw.Clamp(child=self.addon_box, maximum_size=1000), vexpand=True))
        return page

    def _fill_addons(self):
        while (child := self.addon_bar.get_first_child()) is not None:
            self.addon_bar.remove(child)
        while (child := self.addon_box.get_first_child()) is not None:
            self.addon_box.remove(child)
        by_cat = {}
        for p in self.packages:
            by_cat.setdefault(p.category, []).append(p)
        tg = Adw.ToggleGroup()
        tg.add(Adw.Toggle(name="all", label=f"All  {len(self.packages)}"))
        for cat in core.CATEGORY_ORDER:
            if cat in by_cat:
                tg.add(Adw.Toggle(name=cat, label=f"{cat}  {len(by_cat[cat])}"))
        if self.addon_filter != "all" and self.addon_filter not in by_cat:
            self.addon_filter = "all"
        tg.set_active_name(self.addon_filter)
        tg.connect("notify::active-name", self._on_addon_cat)
        self.addon_bar.append(tg)
        self._fill_profile_menu()
        on = sum(p.enabled for p in self.packages)
        off = len(self.packages) - on
        size_on = sum(p.size for p in self.packages if p.enabled)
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
        self._apply_addon_filter()

    def _addon_row(self, p):
        version = p.version if len(p.version) <= 14 else p.version[:12] + "…"
        bits = [b for b in (p.creator[:40], f"v{version}" if version else "", core.human_size(p.size)) if b]
        if p.liveries:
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
        if not p.enabled:
            row.add_suffix(pill("Disabled", "builtin"))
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

    def _on_addon_cat(self, tg, *_):
        self.addon_filter = tg.get_active_name() or "all"
        self._apply_addon_filter()

    def _apply_addon_filter(self):
        q = self.addon_search.get_text().strip().lower()
        for grp in getattr(self, "_addon_groups", []):
            any_visible = False
            for row in grp.rows:
                p = row.package
                hit = not q or q in p.title.lower() or q in p.creator.lower() or q in p.name.lower()
                row.set_visible(hit)
                any_visible |= hit
            grp.set_visible(any_visible and self.addon_filter in ("all", grp.category))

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
        msg = f"Switched to “{name}”: {changed} add-on{'s' if changed != 1 else ''} changed"
        if missing:
            msg += f", {len(missing)} no longer installed"
        if core.sim_running():
            msg += ". Restart MSFS to apply"
        self.toast(msg)
        self.refresh()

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

    def on_variant(self, *_):
        self.variant = self.variant_group.get_active_name() or "all"
        self.flow.invalidate_filter()
        self._update_count()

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
        if not legacy:
            return
        dlg = InstallDialogConvert(self, legacy)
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
                                                "where MSFS doesn't load them.")
        hold.add(Adw.ActionRow(title="Holding folder",
                               subtitle=GLib.markup_escape_text(core.disabled_path() if core.community_path() else "—"),
                               subtitle_selectable=True))
        page.add(hold)
        prefs.add(page)
        prefs.present(self)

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
                new = core.convert_installed(lv, log=self.log)
                self.log(f"✔ Now {os.path.basename(new)}")
                self.ok.append(lv.name)
            except Exception as e:
                self.failed.append(lv.name)
                self.log(f"✘ {e}")
            self.log("")
        GLib.idle_add(self._finished)


# ------------------------------------------------------------------ application

class App(Adw.Application):
    def __init__(self, screenshot=None, page=None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.screenshot, self.page = screenshot, page
        self.pending = []

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.set_accels_for_action("win.preferences", ["<Control>comma"])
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
        if self.page:
            win.stack.set_visible_child_name(self.page)
        if os.environ.get("MLM_PREFS"):  # screenshot testing
            win.show_preferences()
        if os.environ.get("MLM_MADDOG_SETTINGS"):  # screenshot testing
            win.show_maddog_settings()
        if os.environ.get("MLM_REMOVE_DIALOG"):  # screenshot testing
            p = next(p for p in win.packages if p.name == os.environ["MLM_REMOVE_DIALOG"])
            win.confirm_remove_addon(p)
        if os.environ.get("MLM_AIRCRAFT"):  # screenshot testing
            tg = win.aircraft_bar.get_first_child()
            tg.set_active_name(os.environ["MLM_AIRCRAFT"])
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
