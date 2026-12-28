"""Throttle Stops: set an A32NX-style aircraft's lever stops from the real levers, and keep one per throttle."""
import threading
import time
from collections import deque
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import controllers, core, throttles  # noqa: E402
from .checkup_dialog import finding_row  # noqa: E402

esc = GLib.markup_escape_text
WATCH = 0.5         # seconds a lever has to keep still
HOW = {"reverse": "Levers all the way back", "reverse_idle": "The first reverse stop, just behind idle",
       "idle": "Levers at idle", "climb": "The CL stop", "flex_mct": "The FLX MCT stop", "toga": "Levers all the way forward"}


class ThrottleDialog(Adw.Dialog):
    def __init__(self, win, setup, want="", demo=""):
        super().__init__(title=f"{setup.name} Throttle Stops", content_width=720, content_height=760)
        self.win, self.setup, self.want, self.demo = win, setup, want.lower(), demo
        self.reader, self.found, self.open, self.axes = None, [], True, []
        self.taken, self.new, self.recent = {}, None, {}

        self.save_button = Gtk.Button(label="Save", css_classes=["suggested-action"], sensitive=False)
        self.save_button.connect("clicked", lambda *_: self._ask_name())
        bar = Adw.HeaderBar()
        bar.pack_start(self.save_button)
        self.toasts = Adw.ToastOverlay()
        self.page = Adw.PreferencesPage()
        self.toasts.set_child(self.page)
        tv = Adw.ToolbarView(content=self.toasts)
        tv.add_top_bar(bar)
        self.set_child(tv)

        self.now = Adw.PreferencesGroup(title="Calibrations", description="The aircraft keeps one calibration and reads it when it loads. "
                                        "Nothing changes until you save, with MSFS closed.")
        self.now_rows = []
        self.page.add(self.now)

        levers = Adw.PreferencesGroup(title="Levers")
        self.pick = Adw.ComboRow(title="Controller", sensitive=False, subtitle="Looking…")
        self.pick.connect("notify::selected", lambda *_: self._chosen())
        again = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Look again", valign=Gtk.Align.CENTER,
                           css_classes=["flat"])
        again.connect("clicked", lambda *_: self._look())
        self.pick.add_suffix(again)
        levers.add(self.pick)
        self.lever = {}
        for n in setup.engines:
            self.lever[n] = Adw.ComboRow(title=f"Engine {n} lever", sensitive=False)
            self.lever[n].connect("notify::selected", lambda *_: self._forget_taken())
            levers.add(self.lever[n])
        self.reverse = Adw.SwitchRow(title="Reverse is on these levers", active=setup.values["reverse_on_axis"],
                                     subtitle="Off if you use a button or separate levers for reverse")
        self.reverse.connect("notify::active", lambda *_: self._show_stops())
        levers.add(self.reverse)
        self.page.add(levers)

        self.stops = Adw.PreferencesGroup(title="Stops", description="Put all levers in a stop, let go, then press Set. "
                                          "Any order works.")
        self.stop_rows = {}
        for s, label in throttles.STOPS:
            row = Adw.ActionRow(title=esc(label))
            b = Gtk.Button(label="Set", valign=Gtk.Align.CENTER, sensitive=False)
            b.connect("clicked", lambda *_, s=s: self._take(s))
            row.add_suffix(b)
            row.button = b
            self.stop_rows[s] = row
            self.stops.add(row)
        self.page.add(self.stops)
        self.verdict = Adw.PreferencesGroup()
        self.verdict_rows = []
        self.page.add(self.verdict)

        self.connect("closed", self._closed)
        self._show_saved()
        self._show_stops()
        self._look()

    # ---------------- which controller and levers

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
        self.found = []                             # so changing the list below picks nothing yet
        self.pick.set_model(Gtk.StringList.new([c["name"] or "Unnamed controller" for c in got]))
        self.found = got
        self.pick.set_subtitle(error or ("" if got else "None found. Plug one in, then look again"))
        self.pick.set_sensitive(bool(got))
        if got:
            words = [self.want] if self.want else ["throttle", "quadrant", "q-eng"]
            self.pick.set_selected(next((i for i, c in enumerate(got) if any(w in c["name"].lower() for w in words)), 0))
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
        GLib.timeout_add(50, self._tick, self.reader)

    def _drop(self):
        if self.reader:
            self.reader.close()
            self.reader = None
        self.axes, self.recent = [], {}
        self._forget_taken()

    def _closed(self, *_):
        self.open = False
        self._drop()

    def _tick(self, reader):
        if reader is not self.reader:
            return False
        values, _down, error = reader.snapshot()
        if error:
            self._drop()
            self.pick.set_subtitle(error)
            return False
        if not reader.ready:
            return True
        if not self.axes:
            self._fill_levers(reader)
            if not self.axes:
                return False
        now = time.monotonic()
        for c in self.axes:
            seen = self.recent.setdefault(c, deque())
            seen.append((now, values[c]))
            while seen[0][0] < now - WATCH:
                seen.popleft()
        at = []
        for n, row in self.lever.items():
            v = values[self._axis(n)]
            row.set_subtitle(f"{v:.1f}%")
            if self.new:                            # before, it isn't known which way round a lever reads
                at.append(f"Engine {n}: {throttles.where(self.new, n, v, self._backwards(n))}")
        if at:
            self.verdict_rows[0].set_subtitle(esc("Now move the levers to try them, then press Save.\n" + " · ".join(at)))
        return True

    def _fill_levers(self, reader):
        axes = sorted(c for c in reader.axes if not controllers.is_hat(c))
        if not axes:
            self.pick.set_subtitle("This one has no levers")
            return
        self.pick.set_subtitle("")
        names = controllers.axis_names(reader.name)
        self.axes = axes
        for i, n in enumerate(self.setup.engines):
            self.lever[n].set_model(Gtk.StringList.new([controllers.axis_name(c, names) for c in axes]))
            i = i * 2 // len(self.setup.engines) if len(axes) < len(self.setup.engines) else i
            self.lever[n].set_selected(min(i, len(axes) - 1))
            self.lever[n].set_sensitive(True)
        self._forget_taken()
        if self.demo:                               # screenshot testing: as if the levers had been moved
            points = {"reverse": 0, "reverse_idle": 26, "idle": 49.5, "climb": 66, "flex_mct": 83.5, "toga": 100}
            self.set_content_height(1250)
            self.now.set_visible(self.demo == "save")       # so the end of the page fits
            if self.demo == "bad":
                points["climb"] = 40
            self.taken = {s: {n: v for n in self.setup.engines} for s, v in points.items()}
            self._show_stops()
            if self.demo == "save" and throttles.os.environ.get("MLM_ROAMING"):      # only ever on a scratch copy
                self._use(self.new, "Demo")

    def _axis(self, n):
        return self.axes[min(self.lever[n].get_selected(), len(self.axes) - 1)]

    def _backwards(self, n):
        """Whether forward is towards 0%."""
        used = self._used()
        return self.taken[used[-1]][n] < self.taken[used[0]][n]

    # ---------------- setting the stops

    def _used(self):
        return throttles.used_stops({**self.setup.values, "reverse_on_axis": self.reverse.get_active()})

    def _forget_taken(self):
        self.taken = {}
        self._show_stops()

    def _take(self, stop):
        got = {n: throttles.steady([v for _t, v in self.recent.get(self._axis(n), ())]) for n in self.setup.engines}
        if None in got.values():
            self.toasts.add_toast(Adw.Toast(title="A lever is still moving. Let go, then press Set again"))
            return
        self.taken[stop] = got
        self._show_stops()

    def _show_stops(self):
        for r in self.verdict_rows:
            self.verdict.remove(r)
        self.verdict_rows, self.new, wrong = [], None, ""
        used = self._used()
        if all(s in self.taken for s in used):
            try:
                self.new = throttles.calibration(self.setup.values, self.taken, self.reverse.get_active())
            except throttles.ThrottleError as e:
                wrong = str(e)
        for s, row in self.stop_rows.items():
            got = self.taken.get(s)
            row.set_visible(s in used)
            row.set_subtitle(" · ".join(f"Engine {n}: {v:.1f}%" for n, v in got.items()) if got else HOW[s])
            row.button.set_label("Set Again" if got else "Set")
            row.button.set_sensitive(bool(self.axes))
        if wrong:
            self.verdict_rows.append(finding_row("bad", wrong, "Put the levers in that stop and press Set Again."))
        elif self.new:
            self.verdict_rows.append(finding_row("ok", "All stops are set", ""))
        for r in self.verdict_rows:
            self.verdict.add(r)
        self.save_button.set_sensitive(self.new is not None)

    # ---------------- saving

    def _ask_name(self):
        dlg = Adw.AlertDialog(heading="Save These Stops?",
                              body=f"The {self.setup.name} uses them from the next time it loads. The ones it has now are "
                                   "kept in the list of calibrations. An old one with this name is replaced.")
        entry = Gtk.Entry(text=self.reader.name if self.reader else "", placeholder_text="Name",
                          max_length=throttles.MAX_NAME, activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")
        new = self.new
        dlg.connect("response", lambda _d, r: r == "save" and self._use(new, entry.get_text() or "Unnamed"))
        dlg.present(self)

    def _use(self, values, name, keep=True):
        try:
            throttles.write(self.setup, values)
            if keep:
                throttles.keep(self.setup.package, name, values)
        except (core.InstallError, OSError) as e:
            self.toasts.add_toast(Adw.Toast(title=esc(str(e)), timeout=8))
            return
        finally:
            self._reload()
        self.taken = {}
        self._show_stops()
        self.toasts.add_toast(Adw.Toast(title=esc(f"The {self.setup.name} now uses “{throttles.clean_name(name)}”")))

    def _reload(self):
        self.setup = next((s for s in throttles.setups() if s.path == self.setup.path), self.setup)
        self._show_saved()
        self.win.refresh_controls()

    def _show_saved(self):
        for r in self.now_rows:
            self.now.remove(r)
        self.now_rows = []
        have = throttles.saved(self.setup.package)
        using = next((s for s in have if s["values"] == self.setup.values), None)
        bad = throttles.problems(self.setup.values)
        if bad:
            self.now_rows.append(finding_row("warn", "The calibration in use has a fault", ". ".join(bad) + "."))
        elif not using:
            row = Adw.ActionRow(title="In use now", subtitle=f"Set {self.setup.when}, not saved under a name")
            b = Gtk.Button(label="Keep a Copy…", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_: self._ask_keep())
            row.add_suffix(b)
            self.now_rows.append(row)
        for s in sorted(have, key=lambda s: s is not using):
            row = Adw.ActionRow(title=esc(s["name"]), subtitle=esc(f"Saved {s['when']}"))
            if s is using:
                row.add_suffix(Gtk.Label(label="In use", css_classes=["tag", "new"], valign=Gtk.Align.CENTER))
            else:
                b = Gtk.Button(label="Use", valign=Gtk.Align.CENTER, tooltip_text="Put it into the aircraft")
                b.connect("clicked", lambda *_, s=s: self._use(s["values"], s["name"], keep=False))
                row.add_suffix(b)
            drop = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete this saved calibration",
                              valign=Gtk.Align.CENTER, css_classes=["flat"])
            drop.connect("clicked", lambda *_, s=s: self._delete(s))
            row.add_suffix(drop)
            self.now_rows.append(row)
        for r in self.now_rows:
            self.now.add(r)

    def _ask_keep(self):
        dlg = Adw.AlertDialog(heading="Name This Calibration", body="Keeps a copy of the stops in use now.")
        entry = Gtk.Entry(placeholder_text="e.g. TCA quadrant", max_length=throttles.MAX_NAME, activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Keep")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def answered(_d, response):
            if response == "save":
                try:
                    throttles.keep(self.setup.package, entry.get_text(), self.setup.values)
                except OSError as e:
                    self.toasts.add_toast(Adw.Toast(title=esc(f"Couldn't keep it: {e}")))
                self._reload()
        dlg.connect("response", answered)
        dlg.present(self)

    def _delete(self, entry):
        try:
            throttles.forget(entry)
        except OSError as e:
            self.toasts.add_toast(Adw.Toast(title=esc(f"Couldn't delete it: {e}")))
            return
        self._reload()
        toast = Adw.Toast(title=esc(f"Deleted “{entry['name']}”"), button_label="Undo")
        toast.connect("button-clicked", lambda *_: (throttles.write_saved([entry] + throttles.saved()), self._reload()))
        self.toasts.add_toast(toast)
