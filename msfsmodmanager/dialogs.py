"""Add-program, Help, installer and picture dialogs."""
import html
import os
import re
from collections import deque
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gdk, Gio, Gtk, Pango  # noqa: E402

from . import companions  # noqa: E402
from . import core  # noqa: E402
from . import sorting  # noqa: E402
from . import help as helpdoc  # noqa: E402
from . import installers  # noqa: E402
from . import names  # noqa: E402
from . import runlog  # noqa: E402
try:
    from . import pictures  # needs GdkPixbuf, which the app has anyway
except Exception:  # pragma: no cover
    pictures = None
from .widgets import THUMBS, details_expander, label_is_change, placeholder_picture  # noqa: E402
from .installdialog import InstallDialog, ask_start_options  # noqa: E402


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

    def __init__(self, win, page=""):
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
        index = next((i for i, (name, _, _) in enumerate(self.pages) if helpdoc.label(name) == page), 0)
        self.listbox.select_row(self.listbox.get_row_at_index(index))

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


SHORTCUTS = (
    ("General", (("Search this tab", "<Control>f"), ("Install downloads", "<Control>o"),
                 ("Refresh", "F5 <Control>r"), ("Preferences", "<Control>comma"), ("Help", "F1"),
                 ("Keyboard shortcuts", "<Control>question"))),
    ("Tabs", (("Aircraft", "<Control>1"), ("Liveries", "<Control>2"), ("Add-ons", "<Control>3"),
              ("Storage", "<Control>4"), ("Controls", "<Control>5"),
              ("Troubleshooting", "<Control>6"))),
    ("Selecting", (("Stop selecting", "Escape"),)),
)


def shortcuts_dialog():
    dlg = Adw.ShortcutsDialog()
    for title, items in SHORTCUTS:
        section = Adw.ShortcutsSection(title=title)
        for label, accel in items:
            section.add(Adw.ShortcutsItem.new(label, accel))
        dlg.add(section)
    return dlg


class InstallerDialog(InstallDialog):
    """Runs a Windows installer in the MSFS prefix and shows what it prints."""

    def __init__(self, win, source, how):
        self.source, self.how = source, how
        self.prefix = core.find_prefix()
        self.before = sorting.folders()
        self.kept = ""
        super().__init__(win, [])
        self.set_title("Windows Installer")

    def _run(self):
        name = os.path.basename(self.source)
        if not self.prefix:
            self.log("✘ The MSFS 2024 Proton prefix wasn't found. Start the sim once from Steam first.")
            self.offer_help("Proton prefix wasn't found")
            self.failed.append(name)
            GLib.idle_add(self._finished)
            return
        self.log(f"── {name}")
        try:
            self.progress(None)
            found = installers.stage(self.source, self.prefix)
        except (core.InstallError, OSError) as e:
            self.log(f"✘ {e}")
            self.offer_help(str(e))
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
        tail = deque(maxlen=runlog.LINES)      # everything, Wine's own lines included
        portable = False
        community = core.community_path()
        try:
            before = installers.snapshot(self.prefix, community)
            proc = installers.start(exe, self.prefix, self.how)
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    tail.append(line[:300])
                if line and not line.startswith(("wine: ", "fsync:", "esync:", "pressure-vessel")):
                    self.log(line[:300])
            rc = proc.wait()
            portable = installers.is_portable(exe, before, installers.snapshot(self.prefix, community))
            if portable:
                self.log(f"• {name} ran, but installed nothing.")
            elif rc == 0:
                self.log("✔ The installer finished.")
                self.ok.append(name)
            else:
                self.log(f"• The installer closed with code {rc}. If you cancelled it, that's expected.")
                self.failed.append(name)
                GLib.idle_add(self.show_details, runlog.details(rc, "\n".join(tail)))
        except (core.InstallError, OSError) as e:
            self.log(f"✘ {e}")
            self.failed.append(name)
        finally:
            if not portable:
                installers.cleanup(self.prefix)
        GLib.idle_add(self.offer_keep if portable else self._finished, *([exe] if portable else []))

    def offer_keep(self, exe):
        """The program ran from a temporary copy and installed nothing: keep it, or delete the copy."""
        title = os.path.splitext(os.path.basename(exe))[0]
        dlg = Adw.AlertDialog(
            heading="Keep this program?",
            body=f"{title} ran, but didn't install anything. It's probably a program that needs no "
                 "installing.\n\nKeep it, and you can start it from Add-ons → Side Programs. Otherwise the "
                 "app deletes its temporary copy; your download stays where it is.")
        dlg.add_response("no", "Don't Keep")
        dlg.add_response("keep", "Keep and Add")
        dlg.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("keep")
        dlg.set_close_response("no")

        def on_resp(_d, resp):
            if resp == "keep":
                threading.Thread(target=self._keep, args=(exe, title), daemon=True).start()
            else:
                installers.cleanup(self.prefix)
                self.log("Not kept: the temporary copy was deleted.")
                self._finished()
        dlg.connect("response", on_resp)
        dlg.present(self)
        return False

    def _keep(self, exe, title):
        try:
            new = installers.keep(exe, self.prefix)
            self.log(f"✔ Kept in {companions.to_windows(new)}")
            self.kept = title
            if not any(p.path.lower() == companions.to_windows(new).lower() for p in companions.read()):
                if core.sim_running():
                    raise core.InstallError("MSFS is running. Close it, then use Add Program… in Side Programs")
                companions.add(title, new, companions.default_args(new), enabled=False)
            self.log("✔ It's in Add-ons → Side Programs. Launch starts it; its switch makes it start with MSFS.")
            self.ok.append(title)
        except (core.InstallError, OSError) as e:
            self.log(f"✘ {e}")
            self.failed.append(title)
        installers.cleanup(self.prefix)
        GLib.idle_add(self._finished)

    def _finished(self):
        self._stop_pulse()
        self.bar.set_fraction(1.0)
        self.spinner.set_visible(False)
        self.close_btn.set_sensitive(True)
        self.set_can_close(True)
        self.set_title("Installer finished" if self.ok else "Installer closed")
        sorting.record(sorting.folders() - self.before)
        self.win.refresh()
        if self.kept and self.ok:
            self.set_title("Program added")
            self.win.toast(f"{self.kept} is in Add-ons → Side Programs")
        elif self.ok:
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


def failure_dialog(parent, heading, body, details):
    """A failed start: the plain message first, what the program printed under Details."""
    dlg = Adw.AlertDialog(heading=heading, body=body)
    dlg.set_extra_child(details_expander(details))
    dlg.add_response("ok", "OK")
    dlg.set_default_response("ok")
    dlg.set_close_response("ok")
    dlg.present(parent)
    return dlg
