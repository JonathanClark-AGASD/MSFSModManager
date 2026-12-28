"""Go Back buttons and the list of kept previous versions (mixin for Window)."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import core  # noqa: E402
from . import previous  # noqa: E402
from .widgets import plural  # noqa: E402


def _v(version):
    return f"v{version}" if version else "no version number"


def _files(date):
    return f", files from {date}" if date else ""


class PreviousMixin:
    def go_back_button(self, p):
        """For an add-on's row; None when no previous version of it is kept."""
        copy = p is not None and self.previous.get(p.name)
        if not copy:
            return None
        b = Gtk.Button(icon_name="mlm-edit-undo-symbolic", valign=Gtk.Align.CENTER,
                       tooltip_text=f"Go back to the previous version ({_v(copy.version)})")
        b.add_css_class("flat")
        b.connect("clicked", lambda *_: self.confirm_go_back(p.name))
        return b

    def confirm_go_back(self, name):
        copy = self.previous.get(name)
        if copy is None or self.search_blocks("go back"):
            return
        if core.sim_running():
            self.toast("Close MSFS first, then go back")
            return
        now = next((p for p in self.packages if p.name == name), None)
        if now:
            new = core.package_version(now.path)
            heading = f"Go back to the previous {now.title}?"
            body = (f"Installed now: {_v(new)}{_files(previous.files_date(now.path))}\n"
                    f"Previous: {_v(copy.version)}{_files(copy.files)}\n\n"
                    "They swap places: the one installed now is kept, so you can return to it the same way. "
                    "Your settings for it in the sim aren't touched.")
        else:
            heading = f"Put {copy.title} back?"
            body = (f"It isn't installed any more. This puts the kept version back in "
                    f"{'Community2024' if copy.only2024 else 'Community'} ({_v(copy.version)}).")
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("back", "Go Back" if now else "Put Back")
        dlg.set_response_appearance("back", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("back")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "back" and self._go_back(copy))
        dlg.present(self)

    def _go_back(self, copy):
        try:
            previous.go_back(copy.name)
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't go back: {e}")
        else:
            self.toast(f"{copy.title}: back to {_v(copy.version)}" if copy.version
                       else f"{copy.title}: the previous version is back")
        self.refresh()

    def show_previous(self):
        PreviousDialog(self).present(self)


class PreviousDialog(Adw.Dialog):
    """Every kept copy, with Go Back and Remove."""

    def __init__(self, win):
        super().__init__(title="Previous Versions", content_width=620, content_height=460)
        self.win = win
        items = sorted(win.previous.values(), key=lambda c: -c.size)
        installed = {p.name: p for p in win.packages}
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        total = core.human_size(sum(c.size for c in items))
        grp = Adw.PreferencesGroup(
            title=f"{plural(len(items), 'version', 'versions')} kept, {total}" if items else "",
            description="Kept when an update replaced them. There's never more than one per add-on.")
        for c in items:
            now = installed.get(c.name)
            state = f"Installed now: {_v(core.package_version(now.path))}{_files(previous.files_date(now.path))}" if now else "Not installed any more"
            row = Adw.ActionRow(title=GLib.markup_escape_text(now.title if now else c.title), title_lines=1,
                                subtitle=GLib.markup_escape_text(
                                    f"{_v(c.version)}{_files(c.files)} · {core.human_size(c.size)} · kept {c.kept}\n{state}"))
            back = Gtk.Button(label="Go Back" if now else "Put Back", valign=Gtk.Align.CENTER)
            back.connect("clicked", lambda *_, c=c: (self.close(), win.confirm_go_back(c.name)))
            row.add_suffix(back)
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Remove this copy")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda *_, c=c: self._remove([c]))
            row.add_suffix(rm)
            grp.add(row)
        if len(items) > 1:
            everything = Gtk.Button(label="Remove All…", valign=Gtk.Align.CENTER)
            everything.add_css_class("flat")
            everything.connect("clicked", lambda *_: self._remove(items))
            grp.set_header_suffix(everything)
        page.add(grp)
        view.set_content(page)
        self.set_child(view)

    def _remove(self, items):
        self.close()
        what = f"the kept version of {items[0].title}" if len(items) == 1 else f"all {len(items)} kept versions"
        self.win._confirm_removal(
            f"Remove {what}?", f"This takes {core.human_size(sum(c.size for c in items))}. "
            "Installed add-ons aren't touched.",
            lambda: previous.remove(items))
