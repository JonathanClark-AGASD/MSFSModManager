"""Dialogs of the Controls tab: one layout, its note, comparing two, comparing with a saved copy."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import controls  # noqa: E402
from .widgets import pill, plural  # noqa: E402

esc = GLib.markup_escape_text


def _dialog(dlg, page, start=None, end=None):
    tv, hb = Adw.ToolbarView(), Adw.HeaderBar()
    if start is not None:
        hb.set_show_start_title_buttons(False)
        hb.set_show_end_title_buttons(False)
        hb.pack_start(start)
    if end is not None:
        hb.pack_end(end)
    tv.add_top_bar(hb)
    tv.set_content(page)
    dlg.set_child(tv)
    return tv


class LayoutDialog(Adw.Dialog):
    """What every control does in one layout."""

    def __init__(self, win, lay):
        super().__init__(title=lay.name, content_width=720, content_height=680)
        page = Adw.PreferencesPage()
        self.search = Gtk.SearchEntry(placeholder_text="Search controls and actions")
        self.search.connect("search-changed", lambda *_: self._apply())
        self.rows = []
        groups = {}
        for name, does in lay.bindings.items():
            title = "Levers and axes" if controls._rank(name)[0] == 0 else "Hat" if name.startswith("Hat ") else \
                "Buttons" if name.startswith("Button ") else "Keys"
            if title not in groups:
                groups[title] = Adw.PreferencesGroup(title=title)
                page.add(groups[title])
            row = Adw.ActionRow(title=esc(name), subtitle=esc("\n".join(does)), subtitle_selectable=True,
                                tooltip_text="\n".join(lay.raw[d] for d in does))
            groups[title].add(row)
            self.rows.append((groups[title], row, " ".join([name, *does, *(lay.raw[d] for d in does)]).lower()))
        if not lay.bindings:
            empty = Adw.PreferencesGroup()
            empty.add(Adw.ActionRow(title="Nothing is set in this layout"))
            page.add(empty)
        if lay.axes:
            grp = Adw.PreferencesGroup(title="Axis settings", description="Only the ones changed from standard.")
            for ax, got in lay.axes.items():
                grp.add(Adw.ActionRow(title=esc(ax), subtitle=esc(", ".join(f"{k} {v:g}" for k, v in got.items()))))
            page.add(grp)
        tv = _dialog(self, page)
        tv.add_top_bar(Adw.Clamp(child=self.search, maximum_size=600, margin_start=12, margin_end=12, margin_bottom=6))

    def _apply(self):
        q = self.search.get_text().strip().lower()
        shown = {}
        for grp, row, text in self.rows:
            row.set_visible(q in text)
            shown[grp] = shown.get(grp, False) or q in text
        for grp, hit in shown.items():
            grp.set_visible(hit)


class NoteDialog(Adw.Dialog):
    """The note of a layout, and the aircraft it's used for. A reminder only."""

    def __init__(self, win, lay, note):
        super().__init__(title="Note", content_width=560, content_height=640)
        self.win, self.lay, self.note = win, lay, note
        page = Adw.PreferencesPage()
        grp = Adw.PreferencesGroup(title=esc(lay.name), description=esc(f"{lay.device} · {lay.kind} · {lay.summary}"))
        self.entry = Adw.EntryRow(title="Note, such as “PMDG 737, brakes on 1 and 12”", max_length=controls.MAX_NOTE)
        self.entry.set_text(note["note"].replace("\n", " ") if note else "")
        self.entry.connect("entry-activated", lambda *_: self.save())
        grp.add(self.entry)
        page.add(grp)
        planes = Adw.PreferencesGroup(title="Used For", description="A reminder on the Aircraft tab. You still choose "
                                      "the layout in MSFS.")
        find = Gtk.SearchEntry(placeholder_text="Find an aircraft", margin_bottom=6)
        planes.add(find)
        chosen, choices = set(note["aircraft"]) if note else set(), win.aircraft_choices()
        # marked before, but not installed now: kept until it's unticked
        choices = {**{p: f"{p.removeprefix('stock:')} (not installed)" for p in chosen if p not in choices}, **choices}
        self.checks = {}
        for key, name in sorted(choices.items(), key=lambda i: i[0] not in chosen):
            check = Gtk.CheckButton(active=key in chosen, valign=Gtk.Align.CENTER)
            row = Adw.ActionRow(title=esc(name), activatable_widget=check)
            row.add_prefix(check)
            planes.add(row)
            self.checks[key] = (check, row, name.lower())
        find.connect("search-changed", lambda e: [row.set_visible(e.get_text().strip().lower() in name)
                                                  for _c, row, name in self.checks.values()])
        page.add(planes)
        cancel, save = Gtk.Button(label="Cancel"), Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        cancel.connect("clicked", lambda *_: self.close())
        save.connect("clicked", lambda *_: self.save())
        _dialog(self, page, cancel, save)

    def save(self):
        self.win.write_note(self.lay, self.entry.get_text(),
                            [k for k, (c, _r, _n) in self.checks.items() if c.get_active()], self.note)
        self.close()


def _difference_rows(grp, old, new):
    diff = controls.compare(old, new)
    for name, x, y in diff:
        grp.add(Adw.ActionRow(title=esc(name), subtitle_selectable=True, subtitle="\n".join(
            f"<b>{who}</b>  {esc(', '.join(v) or 'nothing')}" for who, v in (("A", x), ("B", y)))))
    if not diff:
        grp.add(Adw.ActionRow(title="No differences", subtitle="Every control does the same in both"))
    return diff


class CompareDialog(Adw.Dialog):
    """Two layouts side by side: only what differs. With `other`, those two and nothing to choose."""

    def __init__(self, win, lay, other=None, names=None):
        super().__init__(title="Compare Layouts", content_width=760, content_height=680)
        self.lay = lay
        # the most likely partners first: same controller, then same kind
        self.others = [other] if other else sorted(
            (x for x in win.layouts if x.file != lay.file),
            key=lambda x: (x.device != lay.device, x.kind != lay.kind))
        self.page, self.grp = Adw.PreferencesPage(), None
        top = Adw.PreferencesGroup()
        a, b = names or (None, None)
        top.add(Adw.ActionRow(title="A", subtitle=esc(a or self._label(lay))))
        if other:
            top.add(Adw.ActionRow(title="B", subtitle=esc(b or self._label(other))))
        else:
            self.pick = Adw.ComboRow(title="B", model=Gtk.StringList.new([self._label(x) for x in self.others]))
            self.pick.connect("notify::selected", lambda *_: self._show(self.others[self.pick.get_selected()]))
            top.add(self.pick)
        self.page.add(top)
        _dialog(self, self.page)
        self._show(self.others[0])

    @staticmethod
    def _label(lay):
        return f"{lay.name} · {lay.kind} · {lay.device}"

    def _show(self, other):
        if hasattr(self, "pick"):           # the list itself may cut a long name short
            self.pick.set_subtitle(esc(self._label(other)))
        if self.grp:
            self.page.remove(self.grp)
        self.grp = Adw.PreferencesGroup()
        n = len(_difference_rows(self.grp, self.lay, other))
        self.grp.set_title(plural(n, "difference", "differences") if n else "The same")
        self.page.add(self.grp)


class CopyDialog(Adw.Dialog):
    """A saved copy of all layouts against the ones the sim has now."""
    SAYS = {"changed": ("Changed", "legacy"), "gone": ("Only in the copy", "legacy"),
            "new": ("New since then", "new"), "same": ("Same", "builtin")}

    def __init__(self, win, copy):
        super().__init__(title="Compare with a Copy", content_width=680, content_height=640)
        page = Adw.PreferencesPage()
        rows = controls.compare_copy(copy, win.layouts)
        count = sum(r[0] != "same" for r in rows)
        grp = Adw.PreferencesGroup(
            title=f"Copy from {esc(copy.created)}" if copy.created else "Copy",
            description=(plural(count, "layout differs", "layouts differ") if count else "Nothing has changed since") +
            ". Nothing here changes the sim's files.")
        for state, old, now in rows:
            lay = now or old
            text = f"{lay.device} · {lay.kind}"
            if state == "changed":
                text += " · " + plural(len(controls.compare(old, now)), "difference", "differences")
            row = Adw.ActionRow(title=esc(lay.name), subtitle=esc(text), activatable=True)
            row.add_suffix(pill(*self.SAYS[state]))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_, s=state, o=old, n=now: (
                CompareDialog(win, o, n, (f"In the copy: {o.name}", f"Now: {n.name}")) if s == "changed" else
                LayoutDialog(win, n or o)).present(self))
            grp.add(row)
        page.add(grp)
        _dialog(self, page)
