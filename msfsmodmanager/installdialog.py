"""The install progress dialog."""
import os
import threading
import traceback
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import convert  # noqa: E402
from . import core  # noqa: E402
from . import help as helpdoc  # noqa: E402
from . import previous  # noqa: E402
from .widgets import details_expander  # noqa: E402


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
        self.view, self.help_button, self.help_topics = view, None, []
        self.set_child(view)
        self.set_can_close(False)
        threading.Thread(target=self._run, daemon=True).start()

    def show_details(self, text):
        """A Details expander with a Copy button under the log."""
        box = details_expander(text)
        for side in ("start", "end", "bottom", "top"):
            getattr(box, f"set_margin_{side}")(12)
        self.view.add_bottom_bar(box)
        return False

    def offer_help(self, message):
        """A button to the Help page about this error, if there is one (from any thread)."""
        topic = helpdoc.topic_for(message)
        if topic:
            GLib.idle_add(self._add_help, topic)

    def _add_help(self, topic):
        if topic in self.help_topics:
            return False
        self.help_topics.append(topic)
        button = Gtk.Button(label=f"Help: {topic.split('. ', 1)[-1]}", halign=Gtk.Align.CENTER,
                            margin_top=8, margin_bottom=8)
        button.connect("clicked", lambda *_: self.win.show_help(topic, self))
        self.view.add_bottom_bar(button)
        self.help_button = button
        return False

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
                                   progress=self.progress, decide=self._decide)
                self.progress(1.0)
                for p in out:
                    self.log(f"✔ Installed as {os.path.basename(p)}")
                self.ok.append(name)
            except core.InstallCancelled as e:
                self.failed.append(name)
                self.log(f"• {e}")
            except core.AlreadyInstalled as e:
                self.conflicts.append((src, e))
                self.log(f"• Skipped: {e}")
            except core.InstallError as e:
                self.failed.append(name)
                self.log(f"✘ {e}")
                self.offer_help(str(e))
            except Exception as e:  # keep the app alive, show what happened
                self.failed.append(name)
                self.log(f"✘ Unexpected error: {e}")
                self.log(traceback.format_exc(limit=3))
            self.log("")
        GLib.idle_add(self._finished)

    def _decide(self, review):
        """Worker thread: ask on the window and wait for the answer."""
        done, answer = threading.Event(), [False]

        def ask():
            review_dialog(self, review, can_switch_on=not core.sim_running(),
                          done=lambda a: (answer.__setitem__(0, a), done.set()))
            return False
        GLib.idle_add(ask)
        done.wait()
        return answer[0]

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
                    "same": f"the same as the one installed (v{e.new})",
                    "changed": ("same version number" + (f" (v{e.new})" if e.new else "") + ", but different files"
                                + (f", from {e.dates[0]} → {e.dates[1]}" if all(e.dates) else ""))}.get(e.change, "already installed")
            lines.append(f"• {os.path.basename(src)}: {what}")
        updates = all(e.change == "newer" or e.change == "changed" and "" < e.dates[0] < e.dates[1]
                      for _, e in self.conflicts)
        heading = "Updates available" if updates else "Already installed"
        body = "\n".join(lines) + "\n\n" + ("Install the new versions?" if updates else "Replace the installed copies?")
        dlg = Adw.AlertDialog(heading=heading, body=body + " The old ones go to the trash.")
        tick = self._keep_tick(dlg, body)
        dlg.add_response("cancel", "Keep Existing")
        dlg.add_response("replace", "Update" if updates else "Replace")
        dlg.set_response_appearance("replace", Adw.ResponseAppearance.SUGGESTED if updates
                                    else Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("replace" if updates else "cancel")

        def on_resp(_d, resp):
            if resp == "replace":
                self.close()
                InstallDialog(self.win, [src for src, _ in self.conflicts],
                              replace="keep" if tick and tick.get_active() else True).present(self.win)
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _keep_tick(self, dlg, body):
        """The tick to keep the old version, with the space it takes; None if nothing can be kept."""
        names = {e.replaces for _, e in self.conflicts if e.replaces}
        if not names:
            return None
        size = core.human_size(sum(p.size for p in self.win.packages if p.name in names))
        many = len(names) > 1
        label = f"Keep the old version{'s' if many else ''} to go back to ({size})"
        if names & set(self.win.previous):
            label += f"\nThe {'ones' if many else 'one'} kept earlier will go to the trash"
        tick = Gtk.CheckButton(child=Gtk.Label(label=label, wrap=True, xalign=0), halign=Gtk.Align.CENTER)
        tick.connect("toggled", lambda t: dlg.set_body(
            body + ("" if t.get_active() else " The old ones go to the trash.")))
        tick.set_active(previous.on_by_default())
        dlg.set_extra_child(tick)
        return tick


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


def review_dialog(parent, review, can_switch_on=True, done=lambda a: None):
    heading, body, buttons = core.review_text(review, can_switch_on)
    dlg = Adw.AlertDialog(heading=heading, body=f"{review.name}\n\n{body}")
    dlg.add_response("cancel", "Cancel")
    for rid, label in buttons:
        dlg.add_response(rid, label)
    dlg.set_response_appearance(buttons[-1][0], Adw.ResponseAppearance.SUGGESTED)
    dlg.set_default_response("cancel")
    dlg.set_close_response("cancel")
    dlg.connect("response", lambda _d, r: done(False if r == "cancel" else (True if r == "install" else r)))
    dlg.present(parent)
    return dlg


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
