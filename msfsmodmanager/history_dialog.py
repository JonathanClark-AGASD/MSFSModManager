"""What Changed: the history of the add-ons, day by day."""
import datetime
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import history  # noqa: E402

esc = GLib.markup_escape_text
PAGE = 100          # groups shown at first, and added by Show More
ICONS = {"added": "list-add-symbolic", "removed": "user-trash-symbolic", "version": "mlm-package-x-generic-symbolic",
         "again": "list-add-symbolic", "files": "mlm-package-x-generic-symbolic", "back": "mlm-edit-undo-symbolic", "on": "mlm-system-run-symbolic", "folder": "mlm-go-jump-symbolic",
         "liveries": "mlm-applications-graphics-symbolic", "sim": "mlm-airplane-symbolic"}


def day(t):
    d, today = datetime.date.fromtimestamp(t), datetime.date.today()
    if d == today:
        return "Today"
    if d == today - datetime.timedelta(days=1):
        return "Yesterday"
    return f"{d:%A, %B} {d.day}" + (f", {d.year}" if d.year != today.year else "")


def when(t):
    """In the middle of a sentence."""
    name = day(t)
    return f"{name.lower() if name in ('Today', 'Yesterday') else name} at {datetime.datetime.fromtimestamp(t):%H:%M}"


class HistoryDialog(Adw.Dialog):
    def __init__(self, win):
        super().__init__(title="What Changed", content_width=680, content_height=620)
        self.win, self.left = win, []
        self.entries = history.entries()
        self.installed = {p.name for p in win.packages}
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.search = Gtk.SearchEntry(placeholder_text="Search add-ons or what happened, such as “switched off”",
                                      margin_start=18, margin_end=18, margin_top=6, margin_bottom=6)
        self.search.connect("search-changed", lambda *_: self._fill())
        view.add_top_bar(self.search)
        self.view = view
        self.set_child(view)
        self._fill()

    @staticmethod
    def words(group):
        """A group in one line, for a latest-change note."""
        e = group[0]
        if len(group) > 1:
            return history.heading(group)
        text = history.describe(e)
        return text if e["what"] == "sim" else f"{e['title']}, {text[0].lower()}{text[1:]}"

    def _fill(self):
        query = self.search.get_text().strip()
        found = history.groups(history.matching(self.entries, query))
        if not found:
            self.view.set_content(Adw.StatusPage(
                icon_name="mlm-list-symbolic", title="Nothing Found" if query else "Nothing Has Changed Yet",
                description="No change matches that." if query else
                "Add-ons you install, update, remove or switch from now on are listed here."))
            return
        self.page, self.group, self.day, self.left = Adw.PreferencesPage(), None, "", found
        self._more()
        self.view.set_content(self.page)

    def _more(self, end=None):
        if end is not None:
            self.page.remove(end)
        now, self.left = self.left[:PAGE], self.left[PAGE:]
        for g in now:
            name = day(g[0]["t"])
            if name != self.day:
                self.group, self.day = Adw.PreferencesGroup(title=name), name
                self.page.add(self.group)
            self.group.add(self._row(g))
        if self.left:
            more = Gtk.Button(label="Show More", halign=Gtk.Align.CENTER, css_classes=["pill"])
            end = Adw.PreferencesGroup()
            more.connect("clicked", lambda *_: self._more(end))
            end.add(more)
            self.page.add(end)

    def _row(self, group):
        e = group[0]
        if len(group) == 1:
            row = self._entry(e)
        else:
            row = Adw.ExpanderRow(title=esc(history.heading(group)))
            for one in sorted(group, key=lambda x: x["title"].lower()):
                row.add_row(self._entry(one, inside=True))
            row.set_subtitle(esc(", ".join(sorted((x["title"] for x in group), key=str.lower))))
            row.set_subtitle_lines(1)
        icon = Gtk.Image(icon_name=ICONS[e["what"]], valign=Gtk.Align.CENTER)
        icon.add_css_class("dim-label")
        row.add_prefix(icon)
        notes = [e["why"]] if e.get("why") else []
        if e.get("since"):
            notes.append(f"Found when the app started. It happened after {when(e['since'])}")
        if notes:
            row.set_subtitle("\n".join(x for x in (row.get_subtitle(), esc(". ".join(notes))) if x))
            row.set_subtitle_lines(3)
        clock = Gtk.Label(label=f"{datetime.datetime.fromtimestamp(e['t']):%H:%M}", valign=Gtk.Align.CENTER)
        clock.add_css_class("dim-label")
        clock.add_css_class("numeric")
        row.add_suffix(clock)
        return row

    def _entry(self, e, inside=False):
        row = Adw.ActionRow(title=esc(e["title"]), subtitle=esc(history.describe(e)), title_lines=1)
        if e["name"] in self.installed:
            row.set_activatable(True)
            row.set_tooltip_text("Show it where it's managed")
            row.connect("activated", lambda *_: (self.close(), self.win.jump_to_package(e["name"])))
        return row
