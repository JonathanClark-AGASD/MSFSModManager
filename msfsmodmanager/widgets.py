"""Shared widget helpers, constants and CSS."""
import os
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gdk, GdkPixbuf, Gtk  # noqa: E402

from . import storage  # noqa: E402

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
.tag.new { background: @accent_bg_color; color: @accent_fg_color; }
.tag.beta { background: alpha(@accent_bg_color, 0.25); color: @accent_color; }
.tag.light { padding: 4px 10px; }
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
/* a switched-off program: only the title label (Adwaita also calls the box around both "title") */
row.program-off label.title { opacity: 0.55; }
/* a switched-off add-on's row is dimmed as a whole: don't dim its second line twice */
row.dim-label label.subtitle { opacity: 1; }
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


def new_pill():
    """Marks an add-on this app installed in the last week."""
    tag = pill("New", "new")
    tag.set_tooltip_text("Installed in the last 7 days")
    return tag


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


def label_is_change(path, lv):
    """Applying the picture that's already shown changes nothing."""
    return bool(path) and path != lv.thumbnail


def details_expander(text):
    """A collapsed "Details" section with the text of a failure and a Copy button."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                        top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
    view.get_buffer().set_text(text)
    scroll = Gtk.ScrolledWindow(min_content_height=140, max_content_height=240, child=view,
                                propagate_natural_height=True)
    scroll.add_css_class("card")
    box.append(scroll)
    copy = Gtk.Button(label="Copy", halign=Gtk.Align.END)
    copy.connect("clicked", lambda b: (b.get_clipboard().set(text), b.set_label("Copied")))
    box.append(copy)
    return Gtk.Expander(label="Details", child=box,
                        expanded=os.environ.get("MLM_FAILURE") == "open")   # screenshot testing
