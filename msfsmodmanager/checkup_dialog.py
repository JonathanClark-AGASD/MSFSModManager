"""Check a Controller: a live view of every axis and button, and guided tests with plain answers."""
import threading
import time
from collections import deque
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

from . import controllers, core  # noqa: E402
from .widgets import _rounded  # noqa: E402

esc = GLib.markup_escape_text
TRACE = 8.0         # seconds of history behind each axis
COUNTDOWN = 3
ICONS = {"bad": ("mlm-dialog-warning-symbolic", "error"), "warn": ("mlm-dialog-warning-symbolic", "warning"),
         "info": ("mlm-help-about-symbolic", "dim-label"), "ok": ("object-select-symbolic", "success")}


def finding_row(level, title, text):
    icon, css = ICONS[level]
    row = Adw.ActionRow(title=esc(title), subtitle=esc(text), subtitle_selectable=True)
    row.add_prefix(Gtk.Image(icon_name=icon, css_classes=[css]))
    return row


class AxisView(Gtk.Box):
    """One axis: its name, a short trace of the last seconds, the reading and a rename button."""

    def __init__(self, code, on_rename):
        super().__init__(spacing=12, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        self.points, self.value = deque(), 0
        self.code = code
        self.label = Gtk.Label(xalign=0, width_chars=22, max_width_chars=22, ellipsize=Pango.EllipsizeMode.END)
        self.append(self.label)
        self.area = Gtk.DrawingArea(hexpand=True, content_height=34)
        self.area.set_draw_func(self._draw)
        self.append(self.area)
        self.number = Gtk.Label(xalign=1, width_chars=6, css_classes=["numeric"])
        self.append(self.number)
        edit = Gtk.Button(icon_name="mlm-document-edit-symbolic", tooltip_text="Name this axis",
                          valign=Gtk.Align.CENTER, css_classes=["flat"])
        edit.connect("clicked", lambda *_: on_rename(code))
        self.append(edit)

    def show_name(self, names):
        text = controllers.axis_name(self.code, names)
        self.label.set_label(text)
        self.label.set_tooltip_text(text)

    def push(self, now, value):
        self.points.append((now, value))
        while self.points[0][0] < now - TRACE:
            self.points.popleft()
        self.value = value
        self.number.set_label(f"{value:.1f}%")
        self.area.queue_draw()

    def _draw(self, area, cr, w, h):
        ink, accent = area.get_color(), Adw.StyleManager.get_default().get_accent_color_rgba()
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.08)
        _rounded(cr, 0, 0, w, h, 6)
        cr.fill()
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.25)      # the middle, where a stick rests
        cr.set_line_width(1)
        cr.move_to(0, round(h / 2) + 0.5)
        cr.line_to(w, round(h / 2) + 0.5)
        cr.stroke()
        if not self.points:
            return
        now = self.points[-1][0]
        at = lambda t, v: (w - 6 - (now - t) / TRACE * (w - 6), 4 + (100 - v) / 100 * (h - 8))
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 1)
        cr.set_line_width(2)
        for i, p in enumerate(self.points):
            (cr.line_to if i else cr.move_to)(*at(*p))
        cr.stroke()
        cr.arc(*at(*self.points[-1]), 3.5, 0, 6.2832)
        cr.fill()


class CheckupDialog(Adw.Dialog):
    def __init__(self, win, want="", test=""):
        super().__init__(title="Check a Controller", content_width=760, content_height=720)
        self.win, self.want, self.auto = win, want.lower(), test
        self.reader, self.found, self.test, self.open = None, [], None, True
        self.result = None

        self.pick = Adw.ComboRow(title="Controller", sensitive=False, subtitle="Looking…")
        self.pick.connect("notify::selected", lambda *_: self._chosen())
        again = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Look again", valign=Gtk.Align.CENTER)
        again.add_css_class("flat")
        again.connect("clicked", lambda *_: self._look())
        self.pick.add_suffix(again)
        self.page = Adw.PreferencesPage()
        top = Adw.PreferencesGroup()
        top.add(self.pick)
        self.page.add(top)

        self.tests = Adw.PreferencesGroup(title="Tests", description="Each one ends with what was measured and what "
                                          "it may point to. Nothing is changed on the controller or in the sim.")
        self.starts = []
        for t in controllers.TESTS:
            row = Adw.ActionRow(title=t[1], subtitle=esc(t[3]))
            start = Gtk.Button(label="Start", valign=Gtk.Align.CENTER)
            start.connect("clicked", lambda *_, t=t: self._start(t))
            row.add_suffix(start)
            self.starts.append(start)
            self.tests.add(row)
        self.page.add(self.tests)

        self.answers = Adw.PreferencesGroup(visible=False)
        self.answer_rows = []
        self.page.add(self.answers)
        self.live = Adw.PreferencesGroup(title="Live", description="Move a control or press a button to see which one it is. "
                                         "Name an axis with its pencil, a button by clicking its number.")
        self.live_rows = []
        self.page.add(self.live)
        self.saved = Adw.PreferencesGroup(title="Saved Results", visible=False)
        self.saved_rows = []
        self.page.add(self.saved)

        self.what = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, css_classes=["title-3"])
        self.count = Gtk.Label(css_classes=["dim-label"])
        self.bar = Gtk.ProgressBar()
        stop = Gtk.Button(label="Cancel Test", halign=Gtk.Align.CENTER)
        stop.connect("clicked", lambda *_: self._cancel())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9, margin_top=12, margin_bottom=12,
                      margin_start=18, margin_end=18)
        for w in (self.what, self.count, self.bar, stop):
            box.append(w)
        self.running = Gtk.Revealer(child=box)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        tv.add_top_bar(self.running)
        tv.set_content(self.page)
        self.set_child(tv)
        self.connect("closed", self._closed)
        self._ready(False)
        self._look()

    # ---------------- which controller

    def _look(self):
        self._drop()
        self.pick.set_sensitive(False)

        def work():
            try:
                got, error = controllers.controllers(), ""
            except core.InstallError as e:
                got, error = [], str(e)
            GLib.idle_add(self._looked, got, error)
        threading.Thread(target=work, daemon=True).start()

    def _looked(self, got, error):
        if not self.open:
            return False
        before = self.want
        self.found = []                             # so changing the list below picks nothing yet
        self.pick.set_model(Gtk.StringList.new([c["name"] or "Unnamed controller" for c in got]))
        self.found = got
        self.pick.set_subtitle(error or ("" if got else "None found. Plug one in, then look again"))
        self.pick.set_sensitive(bool(got))
        if got:
            at = next((i for i, c in enumerate(got) if before and before in c["name"].lower()), 0)
            self.pick.set_selected(at)
            self._chosen()
        return False

    def _chosen(self):
        i = self.pick.get_selected()
        if not self.found or i >= len(self.found):
            return
        c = self.found[i]
        if self.reader and self.reader.controller == c:
            return
        self._drop()
        self.want = c["name"].lower()
        try:
            self.reader = controllers.Reader(c)
        except core.InstallError as e:
            self.pick.set_subtitle(str(e))
            return
        self.reader.controller = c
        self.names = controllers.axis_names(c["name"])
        self._show_answers(None)
        self._show_saved()
        GLib.timeout_add(33, self._tick, self.reader)

    def _drop(self):
        self._cancel()
        if self.reader:
            self.reader.close()
            self.reader = None
        for r in self.live_rows:
            self.live.remove(r)
        self.live_rows, self.axes, self.lights = [], {}, {}
        self._ready(False)

    def _ready(self, yes):
        for b in self.starts:
            b.set_sensitive(yes and self.test is None)
        self.live.set_visible(yes)

    def _closed(self, *_):
        self.open = False
        self._drop()

    # ---------------- live view

    def _build_live(self):
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        for c in sorted(c for c in self.reader.axes if not controllers.is_hat(c)):
            self.axes[c] = AxisView(c, self._rename)
            self.axes[c].show_name(self.names)
            lb.append(Gtk.ListBoxRow(child=self.axes[c], activatable=False))
        if self.axes:
            self.live.add(lb)
            self.live_rows.append(lb)
        hats = {c // 2 * 2 for c in self.reader.axes if controllers.is_hat(c)}
        if hasattr(Adw, "WrapBox"):     # libadwaita 1.7
            flow = Adw.WrapBox(child_spacing=6, line_spacing=6, margin_top=12)
        else:
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=20, margin_top=12)
        for key in [*range(1, len(self.reader.keys) + 1), *(f"hat{c}" for c in sorted(hats))]:
            light = self.lights[key] = Gtk.Label(label="Hat", css_classes=["tag", "builtin", "light"], width_chars=3,
                                                 max_width_chars=24, ellipsize=Pango.EllipsizeMode.END)
            if isinstance(key, int):
                b = Gtk.Button(child=light, css_classes=["flat", "conflict-tag"])
                b.connect("clicked", lambda *_, n=key: self._rename(f"b{n}"))
                flow.append(b)
            else:
                flow.append(light)
        self._show_button_names()
        if self.lights:
            self.live.add(flow)
            self.live_rows.append(flow)

    def _show_button_names(self):
        for n, light in self.lights.items():
            if isinstance(n, int):
                mine = self.names.get(f"b{n}")
                light.set_label(f"{n}  {mine}" if mine else str(n))
                light.get_parent().set_tooltip_text(f"{controllers.button_name(n, self.names)}. Click to name it")

    def _tick(self, reader):
        if reader is not self.reader:
            return False                            # another controller was chosen, or the dialog closed
        values, down, error = reader.snapshot()
        if error:
            self._drop()
            self.pick.set_subtitle(error)
            return False
        if not reader.ready:
            return True
        if not self.live_rows:
            self.pick.set_subtitle("")
            self._build_live()
            self._ready(True)
            if self.auto == "live":                 # screenshot testing: tall enough for the button numbers
                self.set_content_height(1250)
                self.auto = ""
            elif self.auto in ("name", "button"):
                self._rename(min(self.axes) if self.auto == "name" else "b1")
                self.auto = ""
            elif self.auto:
                self._start(next(t for t in controllers.TESTS if t[0] == self.auto))
                self.auto = ""
        now = time.monotonic()
        for c, view in self.axes.items():
            view.push(now, values[c])
        for key, light in self.lights.items():
            if isinstance(key, int):
                on, text = key in down, None
            else:
                x, y = (round(values.get(int(key[3:]) + i, 50) / 50 - 1) for i in (0, 1))
                on, text = bool(x or y), "Hat " + ("up " if y < 0 else "down " if y > 0 else "") + \
                    ("left" if x < 0 else "right" if x > 0 else "")
            if text:
                light.set_label(text.strip())
            (light.add_css_class if on else light.remove_css_class)("new")
        if self.test:
            self._advance(now)
        return True

    def _rename(self, code):
        controller = self.reader.name
        dlg = Adw.AlertDialog(heading="Name for " + (
            f"Button {code[1:]}" if isinstance(code, str) else controllers.axis_name(code)),
                              body="Used here and in new results. Leave it empty for the standard name.")
        entry = Gtk.Entry(text=self.names.get(code, ""), placeholder_text="e.g. " + (
            "Gear up" if isinstance(code, str) else "Mini-stick up/down"),
                          max_length=controllers.MAX_NAME, activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def answered(_d, response):
            if response != "save":
                return
            try:
                controllers.name_axis(controller, code, entry.get_text())
            except OSError as e:
                self.win.toast(f"Couldn't save the name: {e}")
                return
            if self.reader and self.reader.name == controller:
                self.names = controllers.axis_names(controller)
                for view in self.axes.values():
                    view.show_name(self.names)
                self._show_button_names()
        dlg.connect("response", answered)
        dlg.present(self)

    # ---------------- tests

    def _start(self, test):
        self.test, self.began, self.recording = test, time.monotonic(), False
        self._ready(True)
        self._show_answers(None)
        self.what.set_label(test[3])
        self.running.set_reveal_child(True)

    def _advance(self, now):
        gone = now - self.began
        if gone < COUNTDOWN:
            self.count.set_label(f"Starting in {COUNTDOWN - int(gone)}…")
            self.bar.set_fraction(0)
            return
        if not self.recording:
            self.recording = True
            self.reader.record()
        gone -= COUNTDOWN
        key, _name, seconds, _do, answer = self.test
        self.count.set_label("Keep still…" if key == "move" and gone < 3 else f"{max(1, int(seconds - gone + 1))} s left")
        self.bar.set_fraction(min(1, gone / seconds))
        if gone >= seconds:
            test, name = self.test, self.reader.name
            rec = self.reader.stop()
            rec.names = dict(self.names)
            self._end()

            def work():
                result = controllers.make_result(name, test[1], answer(rec))
                GLib.idle_add(lambda: (self.open and self.reader and self.reader.name == name and
                                       self._show_answers(result), False)[1])
            threading.Thread(target=work, daemon=True).start()

    def _end(self):
        self.test = None
        self.running.set_reveal_child(False)
        self._ready(True)

    def _cancel(self):
        if self.test:
            if self.recording:
                self.reader.stop()
            self._end()

    def _show_answers(self, result):
        for r in self.answer_rows:
            self.answers.remove(r)
        self.answer_rows, self.result = [], result
        self.answers.set_visible(result is not None)
        if not result:
            return
        self.answers.set_title(f"Result: {result['test']}")
        for f in result["findings"]:
            self.answer_rows.append(finding_row(f["level"], f["title"], f["text"]))
        box = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=12)
        copy, save = Gtk.Button(label="Copy as Text"), Gtk.Button(label="Save Result")
        copy.connect("clicked", lambda b: (b.get_clipboard().set(controllers.as_text(result)), b.set_label("Copied")))
        save.set_tooltip_text("Keep it here, to compare before and after a repair")
        save.connect("clicked", lambda b: self._save(result, b))
        box.append(copy)
        box.append(save)
        self.answer_rows.append(box)
        for r in self.answer_rows:
            self.answers.add(r)
        self.page.scroll_to_top()

    def _save(self, result, button):
        try:
            controllers.save_result(result)
        except OSError as e:
            button.set_label("Couldn't save")
            button.set_tooltip_text(str(e))
            return
        button.set_label("Saved")
        button.set_sensitive(False)
        self._show_saved()

    def _show_saved(self):
        for r in self.saved_rows:
            self.saved.remove(r)
        self.saved_rows = []
        for res in controllers.results(self.reader.name):
            bad = sum(f["level"] in ("bad", "warn") for f in res["findings"])
            row = Adw.ExpanderRow(title=esc(f"{res['test']}, {res['when']}"),
                                  subtitle=f"{bad} to look at" if bad else "Nothing wrong found")
            drop = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete this result",
                              valign=Gtk.Align.CENTER, css_classes=["flat"])
            drop.connect("clicked", lambda *_, res=res: self._delete(res))
            row.add_suffix(drop)
            for f in res["findings"]:
                row.add_row(finding_row(f["level"], f["title"], f["text"]))
            self.saved.add(row)
            self.saved_rows.append(row)
        self.saved.set_visible(bool(self.saved_rows))

    def _delete(self, res):
        try:
            controllers.delete_result(res)
        except OSError:
            return
        self._show_saved()
