"""The Launch in VR dialog: waits for WiVRn and the headset, then starts the sim by itself."""
import threading
import traceback
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import core, runlog, vr  # noqa: E402
from .dialogs import failure_dialog  # noqa: E402

WIVRN_URL = f"https://flathub.org/apps/{vr.WIVRN_ID}"


class VrDialog(Adw.Dialog):
    def __init__(self, win, profile=None):
        super().__init__(title="Launch in VR", content_width=520)
        self.win, self.profile = win, profile
        self.preflight, self.open = vr.Preflight(), True
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()

        steps = Adw.PreferencesGroup(
            description="MSFS can only use a headset that was connected before it started. "
                        "It starts by itself once the headset is ready.")
        self.wivrn = self._step(steps, "WiVRn")
        self.headset = self._step(steps, "Headset")
        self.sim = self._step(steps, "MSFS 2024")
        page.add(steps)

        self.option_group = Adw.PreferencesGroup(visible=False)
        row = Adw.ActionRow(
            title="MSFS may not find the headset", subtitle_selectable=True,
            subtitle="In Steam, open Properties → General for MSFS 2024 and add this at the start of Launch "
                     f"Options, before anything already there (if it's empty, put %command% after it):\n{vr.OPTION}")
        row.add_prefix(Gtk.Image(icon_name="mlm-dialog-warning-symbolic", css_classes=["warning"]))
        copy = Gtk.Button(label="Copy", valign=Gtk.Align.CENTER)
        copy.connect("clicked", lambda *_: self.get_clipboard().set(vr.OPTION + " "))
        row.add_suffix(copy)
        self.option_group.add(row)
        page.add(self.option_group)

        self.missing_group = Adw.PreferencesGroup(visible=False)
        get = Adw.ButtonRow(title="Get WiVRn from Flathub")
        get.connect("activated", lambda *_: Gtk.UriLauncher(uri=WIVRN_URL).launch(win, None, None))
        self.missing_group.add(get)
        page.add(self.missing_group)

        tv.set_content(page)
        self.set_child(tv)
        self.connect("closed", self._closed)
        self.show_state("checking")
        self._poll()

    @staticmethod
    def _step(group, title):
        row = Adw.ActionRow(title=title)
        row.mark = Gtk.Stack(valign=Gtk.Align.CENTER)
        row.mark.add_named(Adw.Spinner(), "busy")
        row.mark.add_named(Gtk.Image(icon_name="object-select-symbolic", css_classes=["success"]), "done")
        row.mark.add_named(Gtk.Image(icon_name="mlm-dialog-warning-symbolic", css_classes=["warning"]), "problem")
        row.mark.add_named(Gtk.Box(), "later")
        row.add_prefix(row.mark)
        group.add(row)
        return row

    def show_state(self, state):
        connect = "Put it on, open WiVRn in it and connect to this PC. Keep it awake."
        later = "Starts once the headset is connected"
        wivrn, headset, sim = {
            "checking": (("busy", "Checking…"), ("later", ""), ("later", later)),
            "off": (("busy", "Opening it on this PC…"), ("later", connect), ("later", later)),
            "steamvr": (("problem", "SteamVR is open and gets in the way. Close it to go on."),
                        ("later", ""), ("later", later)),
            "missing": (("problem", "Not installed on this PC. Set it up, then open this again."),
                        ("later", ""), ("later", later)),
            "waiting": (("done", "Running"), ("busy", connect), ("later", later)),
            "no-runtime": (("done", "Running"),
                           ("problem", "Connected, but games can't find it yet. If this stays, disconnect "
                                       "in the headset and connect again."), ("later", later)),
            "ready": (("done", "Running"), ("done", "Connected"),
                      ("busy", "Starting. Press Ctrl+Tab in the cockpit to switch to VR.")),
        }[state]
        for row, (mark, text) in ((self.wivrn, wivrn), (self.headset, headset), (self.sim, sim)):
            row.mark.set_visible_child_name(mark)
            row.set_subtitle(text)
        self.missing_group.set_visible(state == "missing")

    def _closed(self, *_):
        self.open = False           # closing the dialog cancels the start

    def _poll(self):
        if not self.open:
            return False

        def work():
            option, error = None, ""
            try:
                state = self.preflight.tick()
                option = vr.option_set()
                if state == "failed":
                    proc = self.preflight.proc
                    error = runlog.details(proc.poll(), proc.output())
            except core.InstallError:
                state = "missing"
            except Exception:       # never leave the dialog waiting for nothing
                traceback.print_exc()
                state, error = "failed", traceback.format_exc()
            GLib.idle_add(self._ticked, state, option, error)
        threading.Thread(target=work, daemon=True).start()
        return False

    def _ticked(self, state, option, error):
        if not self.open:
            return False
        if state == "failed":
            self.close()
            failure_dialog(self.win, "WiVRn didn't open", "MSFS wasn't started.", error)
            return False
        self.option_group.set_visible(option is False)
        self.show_state(state)
        if state == "ready":
            self.close()
            self.win.launch_sim(self.profile, vr_start=True)
        elif state != "missing":
            GLib.timeout_add_seconds(2, self._poll)
        return False
