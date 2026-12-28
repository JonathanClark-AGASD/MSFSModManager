"""Troubleshooting tab (mixin for Window): the search for the add-on that breaks the sim, and quick checks."""
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import core  # noqa: E402
from . import culprit  # noqa: E402
from . import simupdate  # noqa: E402
from . import history  # noqa: E402
from .checkup_dialog import CheckupDialog  # noqa: E402
from .history_dialog import HistoryDialog, when  # noqa: E402
from .widgets import plural  # noqa: E402

esc = GLib.markup_escape_text


def _row(title, subtitle="", icon=None, css=()):
    row = Adw.ActionRow(title=esc(title), subtitle=esc(subtitle))
    if icon:
        row.add_prefix(Gtk.Image(icon_name=icon, css_classes=list(css)))
    return row


def _times(left):
    few, most = left
    return str(most) if few == most else f"{few} to {most}"


class TroubleTabMixin:
    def _build_trouble_page(self):
        self.search_busy = False
        self.sim_status = simupdate.Status()
        self.keep_on = set()            # keys to leave on in the next search
        self.trouble_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                                   margin_top=18, margin_bottom=24, margin_start=12, margin_end=12)
        return Gtk.ScrolledWindow(child=Adw.Clamp(child=self.trouble_box, maximum_size=760), vexpand=True)

    def searching(self):
        """The search under way, or None."""
        return getattr(self, "addon_search_state", None)

    def search_blocks(self, what):
        """While a search runs, says so and returns True: on and off aren't the person's own setup then."""
        if self.searching():
            self.toast(f"Finish or stop the check under Troubleshooting first, then {what}")
            return True
        return False

    def _fill_trouble(self):
        while (child := self.trouble_box.get_first_child()) is not None:
            self.trouble_box.remove(child)
        self.addon_search_state = state = culprit.load()
        self.sim_status = simupdate.status()
        if not state:
            if self.sim_status.before or self.sim_status.waiting:       # news goes first
                self._fill_update()
                self._fill_search_start()
            else:
                self._fill_search_start()
                self._fill_update()
        elif not culprit.ours(state):
            grp = Adw.PreferencesGroup(title="Find the Add-on That Breaks the Sim")
            grp.add(_row("A search is under way for another Community folder",
                         f"Choose it again under Preferences to go on: {state['community']}",
                         "mlm-dialog-warning-symbolic", ["warning"]))
            self.trouble_box.append(grp)
        else:
            self._fill_search(state, culprit.where(state))
        self._fill_quick_checks()

    # ---------------- after a sim update

    def watch_update(self):
        """Every few seconds: show an update that arrived while the app was open."""
        now = simupdate.status()
        if now != self.sim_status and not self.search_busy:
            self._fill_trouble()
            self._update_banner()

    def update_news(self):
        """The banner's text about a sim update, or ""."""
        st = self.sim_status
        return f"MSFS was updated to {st.version}. Check that your add-ons still work" if st.before and not st.told else ""

    def show_update(self):
        try:
            simupdate.told()
        except OSError:
            pass
        self.stack.set_visible_child_name("trouble")
        self._fill_trouble()
        self._update_banner()

    def _fill_update(self):
        st = self.sim_status
        grp = Adw.PreferencesGroup(title="After a Sim Update", description="An update can break add-ons. A test flight "
                                   "tries MSFS with everything off, then with everything on, and finds the culprit if "
                                   "that breaks it.")
        if st.waiting:
            row = _row("An MSFS update is waiting", "Steam installs it before the sim starts. Start the test flight first "
                       "to update with all add-ons off", "mlm-help-about-symbolic")
        elif st.before:
            row = _row(f"MSFS was updated to {st.version}", f"It was {st.before} before", "mlm-help-about-symbolic")
        else:
            row = _row(f"MSFS {st.version}" if st.version else "MSFS", f"This version arrived on {st.date}. The app tells "
                       "you when it changes" if st.version else "Its version couldn't be read, so the app can't tell "
                       "when it's updated")
        if st.before and not st.waiting:
            b = Gtk.Button(label="All Fine", valign=Gtk.Align.CENTER, tooltip_text="Already tried: don't show this update again")
            b.connect("clicked", lambda *_: self._update_dealt_with())
            row.add_suffix(b)
        go = Gtk.Button(label="Test Flight…", valign=Gtk.Align.CENTER,
                        sensitive=any(p.enabled for p in self.packages) and not self.search_busy)
        if st.before or st.waiting:
            go.add_css_class("suggested-action")
        go.connect("clicked", lambda *_: self.ask_search(test_flight=True))
        row.add_suffix(go)
        grp.add(row)
        self.trouble_box.append(grp)

    def _update_dealt_with(self):
        try:
            simupdate.dealt_with()
        except OSError as e:
            self.toast(f"Couldn't save that: {e}")
        self._fill_trouble()
        self._update_banner()

    def _finish(self, state, leave_off=()):
        """The end of a search, not a stop halfway: a test flight's update has been dealt with."""
        culprit.finish(state, leave_off)
        if "update" in state:
            simupdate.dealt_with()

    # ---------------- quick checks

    def _fill_quick_checks(self):
        grp = Adw.PreferencesGroup(title="Quick Checks", description=None if self.searching() else
                                   "Worth a look first: these need no sim start.")
        n = len(getattr(self, "conflicts", ()))
        last = history.groups(history.entries()[-300:])[:1]
        last = f"Latest: {HistoryDialog.words(last[0])}, {when(last[0][0]['t'])}" if last else "Nothing has changed yet"
        for title, text, icon, go in (
                ("What Changed", last, "mlm-list-symbolic", lambda: HistoryDialog(self).present(self)),
                ("Health Check", "Add-ons that are in the wrong place, incomplete or missing their aircraft",
                 "mlm-health-symbolic", lambda: self._show_addon_part("Health")),
                ("Duplicate Airports", f"{plural(n, 'airport is', 'airports are')} in more than one add-on" if n else
                 "No airport is in more than one add-on", "mlm-mark-location-symbolic",
                 (lambda: self._show_addon_part("Conflicts")) if n else None),
                ("Check a Controller", "Drift, flickering, interference and worn buttons", "mlm-gaming-symbolic",
                 lambda: CheckupDialog(self).present(self))):
            row = _row(title, text, icon)
            if go:
                row.set_activatable(True)
                row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
                row.connect("activated", lambda *_, go=go: go())
            grp.add(row)
        self.trouble_box.append(grp)

    def _show_addon_part(self, name):
        self.stack.set_visible_child_name("addons")
        self._select_addon_cat(name)

    # ---------------- before a search

    def _fill_search_start(self):
        on = [p for p in self.packages if p.enabled]
        grp = Adw.PreferencesGroup(
            title="Find the Add-on That Breaks the Sim",
            description="For crashes, freezes or endless loading. The app switches some add-ons off, you start MSFS "
                        "and say whether it works, and it narrows it down. Everything is put back at the end.")
        keep = Adw.ExpanderRow(title="Keep on during the search", subtitle=self._keep_text())
        keep.set_tooltip_text("Only for add-ons you need to see the problem, such as the aircraft it happens in")
        for p in sorted(on, key=lambda p: p.title.lower()):
            if p.category == "Liveries":
                continue
            k = culprit.key(p)
            tick = Gtk.CheckButton(active=k in self.keep_on, valign=Gtk.Align.CENTER)
            tick.connect("toggled", self._on_keep, k, keep)
            row = _row(p.title, p.category)
            row.add_prefix(tick)
            row.set_activatable_widget(tick)
            keep.add_row(row)
        grp.add(keep)
        self.trouble_box.append(grp)
        go = Gtk.Button(label="Start the Search…", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"],
                        sensitive=bool(on) and not self.search_busy)
        go.connect("clicked", lambda *_: self.ask_search())
        self.trouble_box.append(go)

    def _keep_text(self):
        names = [p.title for p in self.packages if culprit.key(p) in self.keep_on]
        return esc(", ".join(names) if names else "Nothing. Choose the aircraft or airport the problem happens in, "
                                                  "if it only happens there")

    def _on_keep(self, tick, key, row):
        (self.keep_on.add if tick.get_active() else self.keep_on.discard)(key)
        row.set_subtitle(self._keep_text())

    def ask_search(self, test_flight=False):
        try:
            state = culprit.plan(self.packages, self.liveries, () if test_flight else self.keep_on,
                                 self.sim_status.version if test_flight else None)
        except core.InstallError as e:
            self.toast(str(e))
            return
        dlg = Adw.AlertDialog(
            heading="Start a test flight?" if test_flight else "Start the search?",
            body=(f"{plural(len(state['order']), 'add-on', 'add-ons')} will be switched off for the first start of MSFS, and "
                  "on again for the second. Only if that breaks the sim, more starts follow to find out which one it is."
                  "\n\nNothing is deleted. You can stop at any time, and everything goes back to how it is now.")
            if test_flight else f"{plural(len(state['order']), 'add-on', 'add-ons')} will be switched off for the first check. It takes "
                 f"about {_times(culprit.where(state).left)} starts of MSFS, and you can close this app in between. "
                 "\n\nNothing is deleted. You can stop at any time, and everything goes back to how it is now.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("go", "Start")
        dlg.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "go" and self._search_do(lambda: culprit.start(state)))
        dlg.present(self)

    # ---------------- during a search

    def _fill_search(self, state, step):
        names = lambda keys: sorted((state["titles"].get(k, k) for k in keys), key=str.lower)
        wrong = culprit.out_of_place(state, self.packages, step.on)
        n = len(state["answers"]) + 1
        grp = Adw.PreferencesGroup()
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        if step.kind == "fine":
            grp.set_title("Everything Works")
            grp.set_description("MSFS works with all your add-ons on" + (f", in version {self.sim_status.version}."
                                                                         if self.sim_status.version else "."))
            grp.add(_row("Your add-ons are as they were", icon="object-select-symbolic", css=["success"]))
            self._search_button(buttons, "Finish", lambda: self._finish(state), "suggested-action")
        elif step.kind == "found":
            grp.set_title("Found It" if len(step.culprits) == 1 else "Found Them")
            grp.set_description("MSFS works without " + ("it" if len(step.culprits) == 1 else "these") +
                                ". Look for an update, or ask its maker. If it only breaks the sim together with "
                                "another add-on, leaving this one off helps too.")
            for t in names(step.culprits):
                grp.add(_row(t, "Breaks the sim", "mlm-dialog-warning-symbolic", ["error"]))
            self._search_button(buttons, "Finish and Leave It Off" if len(step.culprits) == 1 else
                                "Finish and Leave Them Off", lambda: self._finish(state, step.culprits),
                                "suggested-action", "Everything else is back on")
            self._search_button(buttons, "Put Everything Back", lambda: self._finish(state), None, "Everything is back on")
        elif step.kind == "other":
            kept = names(state["always"])
            grp.set_title("It's Not One of These Add-ons")
            grp.set_description("MSFS breaks even with " + ("only the ones you kept on: " + esc(", ".join(kept)) if kept else
                                                            "all of them switched off") + ".")
            if kept:
                grp.add(_row("One of the add-ons kept on", "Put everything back, then search again without keeping them on"))
            grp.add(_row("Marketplace add-ons", "The app can't switch these. Use My Library in the sim"))
            grp.add(_row("Programs that start with MSFS", "Add-ons → Programs shows them, with a switch for each"))
            if "update" in state:
                grp.add(_row("The update", "Others may have the same trouble: look in the MSFS forums for a fix"))
            grp.add(_row("The sim itself", "Graphics settings, the rolling cache (see Storage) or a damaged install: "
                                           "Steam can verify its files"))
            self._search_button(buttons, "Put Everything Back", lambda: self._finish(state), "suggested-action",
                                "Everything is back on")
        else:
            flight = "update" in state and step.kind in ("none", "all")
            grp.set_title(f"Test Flight, Part {n} of 2" if flight else f"Check {n}")
            total = len(state["order"]) + len(state["always"])
            grp.set_description(
                ("All add-ons are off, to see if the new version works without them. If an update is waiting, it installs "
                 "now." if flight and step.kind == "none" else
                 "All add-ons are on again, to see if they work with the new version." if step.kind == "all" else
                 "All add-ons are off, to see if the sim works without them." if not step.on else
                 "Only the add-ons you kept on are on." if step.kind == "none" else
                 "Everything is on except what was found and what needs it. This makes sure it was the only one."
                 if step.kind == "confirm" else f"{len(step.on)} of {total} add-ons are on.") +
                ("" if flight else
                 f" About {_times(step.left)} more {'start' if step.left[1] == 1 else 'starts'} of MSFS, this one included."))
            if wrong:
                row = _row(f"{plural(len(wrong), 'add-on was', 'add-ons were')} switched since", "Put them the way this "
                           "check needs them", "mlm-dialog-warning-symbolic", ["warning"])
                b = Gtk.Button(label="Set Up Again", valign=Gtk.Align.CENTER, sensitive=not self.search_busy)
                b.connect("clicked", lambda *_: self._search_do(lambda: culprit.set_up(state)))
                row.add_suffix(b)
                grp.add(row)
            row = _row("1. Start MSFS", "If it offers Safe Mode, choose Normal Mode: Safe Mode leaves all add-ons out")
            b = Gtk.Button(label="Launch MSFS", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_: self.launch_sim())
            row.add_suffix(b)
            grp.add(row)
            grp.add(_row("2. Fly for a few minutes", "Load a flight you often do, with an add-on aircraft or airport if "
                                                     "any are on") if flight else _row("2. Do what usually breaks it", "For something that only happens sometimes, try for longer: "
                                                         "one wrong answer leads to the wrong add-on"))
            grp.add(_row("3. Close MSFS and answer here"))
            for label, works, css in (("It Works", True, None), ("Broken" if flight else "Still Broken", False, None)):
                self._search_button(buttons, label, lambda works=works: culprit.answer(state, works), css,
                                    blocked=bool(wrong))
        self.trouble_box.append(grp)
        self.trouble_box.append(buttons)

        more, lists = Adw.PreferencesGroup(), 0
        for title, keys in (("Found so far", step.culprits if step.kind in ("some", "confirm") else ()),
                            ("Still suspect", step.suspects), ("On for this check", step.on if step.kind not in ("found", "all", "fine") else ())):
            if keys:
                exp = Adw.ExpanderRow(title=title, subtitle=str(len(keys)))
                for t in names(keys):
                    exp.add_row(_row(t))
                more.add(exp)
                lists += 1
        if lists:
            self.trouble_box.append(more)
        rest = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        if state["answers"]:
            last = "it works" if state["answers"][-1] else "broken"
            self._search_button(rest, f"Take Back “{last.capitalize()}”", lambda: culprit.take_back(state), "flat",
                                tip="Go back to the check before")
        if step.kind not in ("found", "other", "fine"):
            self._search_button(rest, "Stop and Put Everything Back", lambda: culprit.finish(state), "flat",
                                "Everything is back on")
        self.trouble_box.append(rest)

    def _search_button(self, box, label, do, css, done="", tip=None, blocked=False):
        b = Gtk.Button(label=label, sensitive=not self.search_busy and not blocked, tooltip_text=tip)
        if css != "flat":
            b.add_css_class("pill")
        if css:
            b.add_css_class(css)
        b.connect("clicked", lambda *_: self._search_do(do, done))
        box.append(b)

    def _search_do(self, do, done=""):
        """Run a step of the search in the background, then read everything again."""
        if self.search_busy:
            return
        self.search_busy = True
        self._fill_trouble()

        def work():
            try:
                do()
                error = ""
            except (core.InstallError, OSError) as e:
                error = str(e)
            GLib.idle_add(finished, error)

        def finished(error):
            self.search_busy = False
            self.refresh()
            if error or done:
                self.toast(error or done)
            return False
        threading.Thread(target=work, daemon=True).start()
