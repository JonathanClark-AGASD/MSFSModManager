"""GTK4 / libadwaita desktop app."""
import os
import subprocess
import sys
import threading
import traceback
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Adw, GLib, Gdk, Gio, Gtk  # noqa: E402

from . import __version__  # noqa: E402
from . import backup  # noqa: E402
from . import batch  # noqa: E402
from . import companions  # noqa: E402
from . import core  # noqa: E402
from . import culprit  # noqa: E402
from . import simupdate  # noqa: E402
from . import sorting  # noqa: E402
from . import installers  # noqa: E402
from . import launcher  # noqa: E402
from . import names  # noqa: E402
from . import history  # noqa: E402
from . import previous  # noqa: E402
from . import runlog  # noqa: E402
from . import selfupdate  # noqa: E402
from . import vr  # noqa: E402
from .backup_dialogs import BackupDialog, RestoreDialog  # noqa: E402
from .widgets import APP_ID, CSS, PROJECT_URL, THUMBS, plural, set_picture_size  # noqa: E402
from .installdialog import InstallDialog, ask_start_options  # noqa: E402
from .dialogs import AddProgramDialog, HelpDialog, InstallerDialog, failure_dialog, shortcuts_dialog  # noqa: E402
from .vr_dialog import VrDialog  # noqa: E402
from .sidemenu import SideMenuMixin  # noqa: E402
from .select_tab import SelectMixin  # noqa: E402
from .aircraft_tab import AircraftTabMixin  # noqa: E402
from .storage_tab import StorageTabMixin  # noqa: E402
from .addons_tab import AddonsTabMixin  # noqa: E402
from .liveries_tab import LiveriesTabMixin  # noqa: E402
from .controls_tab import ControlsTabMixin  # noqa: E402
from .history_dialog import HistoryDialog  # noqa: E402
from .previous_dialog import PreviousMixin  # noqa: E402
from .trouble_tab import TroubleTabMixin  # noqa: E402


# ------------------------------------------------------------------ main window

TABS = ("aircraft", "all", "addons", "storage", "controls", "trouble")   # in the header's order: Ctrl+1 to 6


class Window(SideMenuMixin, AircraftTabMixin, StorageTabMixin, AddonsTabMixin, LiveriesTabMixin,
             ControlsTabMixin, TroubleTabMixin, PreviousMixin, SelectMixin, Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="MSFS 24 Mod Manager", default_width=1180, default_height=780)
        self.liveries = []
        self.variant = "all"
        self.pending_removals = []
        self.previous = {}              # kept previous versions, by package name
        self.sort_modes = core.load_settings().get("sort")
        if not isinstance(self.sort_modes, dict):
            self.sort_modes = {}
        if os.environ.get("MLM_SORT"):   # screenshot testing: every tab's sort order, not saved
            self.sort_modes = dict.fromkeys(("aircraft", "all", "addons"), os.environ["MLM_SORT"])
        self.dates, self.new_names = {}, set()
        self._init_select()
        backup.clean_staging()
        self.connect("close-request", self._on_close)
        GLib.timeout_add_seconds(10, self._watch_sim)

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        self.toasts.set_child(view)

        hb = Adw.HeaderBar()
        install_menu = Gio.Menu()
        install_menu.append("Run Windows Installer…", "win.run-installer")
        add = Adw.SplitButton(label="Install…", menu_model=install_menu,
                              tooltip_text="Install liveries and add-ons from downloads (.zip, .rar, .7z)",
                              dropdown_tooltip="More ways to install, such as a Windows installer (.exe or .msi)")
        add.add_css_class("suggested-action")
        add.connect("clicked", self.on_add)
        hb.pack_start(add)
        self.install_button = add
        self.launching = None       # a launcher.Launch while the sim is starting
        self.checking_vr = False    # while an ordinary start checks for WiVRn without a headset
        self.play_menu = Gio.Menu()
        self.play_button = Adw.SplitButton(menu_model=self.play_menu,
                                           dropdown_tooltip="Start MSFS in VR or with an add-on profile")
        self.play_content = Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Launch MSFS")
        self.play_button.set_child(self.play_content)
        self.play_button.connect("clicked", lambda *_: self.launch_sim())
        hb.pack_start(self.play_button)
        act = Gio.SimpleAction.new("launch-profile", GLib.VariantType.new("s"))
        act.connect("activate", lambda _a, v: self.launch_sim(v.get_string()))
        self.add_action(act)
        self.vr_action = Gio.SimpleAction.new("launch-vr", None)
        self.vr_action.connect("activate", lambda *_: self.launch_vr())
        self.add_action(self.vr_action)
        menu = Gio.Menu()
        menu.append("Refresh", "win.refresh")
        menu.append("Preferences", "win.preferences")
        sizes = Gio.Menu()
        for key, label in (("small", "Small"), ("medium", "Medium"), ("large", "Large")):
            sizes.append(label, f"win.picture-size::{key}")
        menu.append_submenu("Picture Size", sizes)
        menu.append("Run Windows Installer…", "win.run-installer")
        menu.append("Open Community Folder", "win.open-community")
        menu.append("What Changed", "win.history")
        menu.append("Back Up…", "win.back-up")
        menu.append("Restore…", "win.restore")
        if hasattr(Adw, "ShortcutsDialog"):   # libadwaita 1.8
            menu.append("Keyboard Shortcuts", "win.shortcuts")
        menu.append("Help", "win.help")
        menu.append("About MSFS 24 Mod Manager", "win.about")
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda *_: self.refresh())
        hb.pack_end(refresh)

        size = os.environ.get("MLM_PICTURE_SIZE") or core.load_settings().get("picture_size", "medium")
        set_picture_size(size)
        act = Gio.SimpleAction.new_stateful("picture-size", GLib.VariantType.new("s"), GLib.Variant("s", size))
        act.connect("activate", self.on_picture_size)
        self.add_action(act)
        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        hb.set_title_widget(switcher)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1340px"))
        narrow.add_setter(switcher, "policy", Adw.ViewSwitcherPolicy.NARROW)    # the names under the icons
        self.add_breakpoint(narrow)
        view.add_top_bar(hb)

        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self.on_banner)
        view.add_top_bar(self.banner)
        self.update_banner = Adw.Banner(title="Mod Manager was updated. Restart it to use the new version.",
                                        button_label="Restart")
        self.update_banner.connect("button-clicked", lambda *_: self.restart_app())
        self.connect("notify::visible-dialog", lambda *_: self._check_updated())
        view.add_top_bar(self.update_banner)

        self.stack.add_titled_with_icon(self._build_aircraft_page(), "aircraft", "Aircraft", "mlm-airplane-symbolic")
        self.stack.add_titled_with_icon(self._build_all_page(), "all", "Liveries", "mlm-list-symbolic")
        self.stack.add_titled_with_icon(self._build_addons_page(), "addons", "Add-ons", "mlm-addon-symbolic")
        self.stack.add_titled_with_icon(self._build_storage_page(), "storage", "Storage",
                                        "mlm-drive-harddisk-symbolic")
        self.stack.add_titled_with_icon(self._build_controls_page(), "controls", "Controls", "mlm-gaming-symbolic")
        self.stack.add_titled_with_icon(self._build_trouble_page(), "trouble", "Troubleshooting",
                                        "mlm-troubleshoot-symbolic")
        # first-run screen when the Community folder can't be found
        self.outer = Gtk.Stack()
        self.outer.add_named(self.stack, "app")
        choose = Gtk.Button(label="Choose Community Folder…", halign=Gtk.Align.CENTER)
        choose.add_css_class("pill")
        choose.add_css_class("suggested-action")
        choose.connect("clicked", lambda *_: self.choose_community())
        self.setup_page = Adw.StatusPage(
            icon_name="mlm-airplane-symbolic", title="MSFS 2024 Community folder not found",
            description="The Steam version of Microsoft Flight Simulator 2024 wasn't found in your Steam "
                        "libraries. If it's installed somewhere else, choose its Community folder. "
                        "Start the sim once first so it creates the folder.",
            child=choose)
        self.outer.add_named(self.setup_page, "setup")
        view.set_content(self.outer)
        view.add_bottom_bar(self._build_select_bar())
        self.set_content(self.toasts)

        for name, cb in (("refresh", lambda *_: self.refresh()),
                         ("open-community", self.on_open_community),
                         ("about", self.on_about),
                         ("help", lambda *_: self.show_help()),
                         ("preferences", lambda *_: self.show_preferences()),
                         ("history", lambda *_: HistoryDialog(self).present(self)),
                         ("back-up", lambda *_: self.search_blocks("back up") or BackupDialog(self).present(self)),
                         ("restore", lambda *_: self.search_blocks("restore") or RestoreDialog(self).present(self)),
                         ("run-installer", lambda *_: self.run_installer()),
                         ("shortcuts", lambda *_: self._shortcut(lambda: shortcuts_dialog().present(self))),
                         ("install", lambda *_: self._shortcut(lambda: self.on_add())),
                         ("search", lambda *_: self._shortcut(self.focus_search)),
                         *((f"tab-{n}", lambda *_, p=page: self._shortcut(
                             lambda: self.stack.set_visible_child_name(p))) for n, page in enumerate(TABS, 1))):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._fill_storage())

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        drop.connect("enter", lambda *_: (self.stack.add_css_class("drop-hint"), Gdk.DragAction.COPY)[1])
        drop.connect("leave", lambda *_: self.stack.remove_css_class("drop-hint"))
        self.add_controller(drop)

        self.refresh()
        last = backup.last_restore()
        if last and last[2]:
            self.toast("A restore was interrupted. Undo it under Menu → Restore…")

    # ---------------- keyboard shortcuts

    def _shortcut(self, fn):
        """Shortcuts for the main window: not behind a dialog, or before the sim is found."""
        if self.get_visible_dialog() is None and self.outer.get_visible_child_name() == "app":
            fn()

    def focus_search(self):
        entry = {"aircraft": self.aircraft_search, "all": self.all_search, "addons": self.addon_search,
                 "storage": self.storage_search, "controls": self.control_search}.get(self.stack.get_visible_child_name())
        if entry:                   # Troubleshooting has nothing to search
            entry.grab_focus()

    # ---------------- data

    def refresh(self):
        found = bool(core.community_path(refresh=True))
        self.outer.set_visible_child_name("app" if found else "setup")
        self.liveries = core.scan_all()
        self.packages = core.scan_packages()
        self.previous = previous.copies()
        sorting.note(self.packages)
        self.dates, self.new_names = sorting.dates(), sorting.new_names()
        if found and not culprit.load():        # what a search switches isn't the person's doing
            try:
                history.look(self.packages, sorting.installed())
            except OSError:
                pass
        self._livery_sizes = {}
        self._study_conversions()
        self._read_controls()       # the aircraft rows mention them
        self._fill_all()
        self._fill_aircraft()
        self._fill_controls()
        self._fill_addons()
        self._fill_trouble()
        self._update_banner()
        self._scan_storage()

    def _update_play(self, running=None):
        if self.launching:
            label, tip, ready = "Starting MSFS…", "Waiting for the sim to start", False
        elif core.sim_running() if running is None else running:
            label, tip, ready = "MSFS Is Running", "Microsoft Flight Simulator 2024 is running", False
        else:
            label, tip, ready = ("Launch MSFS", "Start Microsoft Flight Simulator 2024 through Steam, with "
                                                "the Linux side programs switched on in Side Programs", True)
        self.play_content.set_label(label)
        self.play_button.set_tooltip_text(tip)
        self.play_button.set_sensitive(ready)
        self.vr_action.set_enabled(ready)

    def launch_vr(self, profile=None):
        """Start the sim once WiVRn has a headset connected (see vr.py for why the order matters)."""
        if not self.launching and not self.checking_vr:
            VrDialog(self, profile).present(self)

    def _ask_vr(self, profile):
        dlg = Adw.AlertDialog(
            heading="Headset not connected",
            body="WiVRn is open, but no headset is connected to it. If MSFS starts now, it can't switch to "
                 "VR until you restart it.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("flat", "Start Without VR")
        dlg.add_response("vr", "Wait for Headset")
        dlg.set_response_appearance("vr", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("vr")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, resp: self.launch_vr(profile) if resp == "vr" else
                    self.launch_sim(profile, checked=True) if resp == "flat" else None)
        dlg.present(self)

    def _check_vr(self, profile):
        """Before an ordinary start: WiVRn open without a headset means VR was probably wanted."""
        self.checking_vr = True

        def done(state):
            self.checking_vr = False
            if state in ("waiting", "no-runtime"):
                self._ask_vr(profile)
            else:
                self.launch_sim(profile, checked=True)
            return False
        threading.Thread(target=lambda: GLib.idle_add(done, vr.status()), daemon=True).start()

    def launch_sim(self, profile=None, vr_start=False, checked=False):
        if self.launching or self.checking_vr or profile and self.search_blocks("switch profiles"):
            return
        if not vr_start and not checked:
            self._check_vr(profile)
            return
        try:
            self.launching, result = launcher.begin(profile)
        except (core.InstallError, OSError) as e:
            self.toast(f"MSFS wasn't started: {e}")
            if profile:
                self.refresh()      # part of the profile may have been applied
            else:
                self._update_play()
            return
        self.launching.vr = vr_start
        self.toast((self._profile_message(profile, *result) + ". " if result else "")
                   + ("Starting MSFS… Press Ctrl+Tab in the cockpit for VR" if vr_start else "Starting MSFS…"))
        if profile:
            self.refresh()
        self._update_play()
        GLib.timeout_add_seconds(3, self._poll_launch)

    def _poll_launch(self):
        launch = self.launching

        def work():
            try:
                got = launch.tick()
            except Exception as e:      # never leave the button stuck on Starting
                traceback.print_exc()
                got = "error", [], [str(e)]
            if got[0] == "running" and launch.vr and vr.status() != "ready":
                launch.lost_headset = True
            GLib.idle_add(self._launch_ticked, *got)
        threading.Thread(target=work, daemon=True).start()
        return False

    def _launch_ticked(self, state, started, failed):
        launch = self.launching
        if state == "waiting":
            GLib.timeout_add_seconds(3, self._poll_launch)
            return False
        self.launching = None
        for name, proc in launch.programs:
            self.watch_start(name, proc)
        if state == "failed":
            self._say_launch_failed(launch.proc)
        elif state == "timeout":
            self.toast(f"MSFS didn't start within {launcher.TIMEOUT // 60} minutes, "
                       "so no side programs were started")
        elif failed:
            self.toast(f"Couldn't start {'; '.join(failed)}")
        elif started:
            self.toast(f"Started {', '.join(started)}")
        if launch.lost_headset:
            dlg = Adw.AlertDialog(
                heading="Headset disconnected",
                body="The headset disconnected while MSFS was starting. Connect it again in WiVRn. If Ctrl+Tab "
                     "then shows a black screen, quit MSFS and use Launch in VR again.")
            dlg.add_response("ok", "OK")
            dlg.present(self)
        self._update_play(True if state == "running" else None)
        return False

    def _say_launch_failed(self, proc):
        def work():             # reading the output can take a moment
            text = runlog.details(proc.poll(), proc.output())
            GLib.idle_add(lambda: (failure_dialog(
                self, "MSFS wasn't started",
                "Couldn't open Steam to start MSFS. Check that Steam is installed and opens steam:// links.",
                text), False)[1])
        threading.Thread(target=work, daemon=True).start()

    def show_help(self, page="", parent=None):
        HelpDialog(self, page).present(parent or self)

    def _update_banner(self):
        self._update_play()
        legacy = [lv for lv in self.liveries if lv.path in getattr(self, "convertible", {})]
        self._legacy = legacy
        search = self.searching()
        if search:
            off = sum(not p.enabled and culprit.key(p) in search["titles"] for p in self.packages)
            self.banner.set_title(("Test flight after a sim update: " if "update" in search and
                                   culprit.where(search).kind in ("none", "all", "fine") else
                                   "Looking for the add-on that breaks the sim: ") +
                                  (f"{plural(off, 'add-on is', 'add-ons are')} switched off for now" if off else "all add-ons are on"))
            self.banner.set_button_label("Show")
            self.banner.set_revealed(True)
        elif self.update_news():
            self.banner.set_title(self.update_news())
            self.banner.set_button_label("Show")
            self.banner.set_revealed(True)
        elif legacy:
            planes = {self.convertible[lv.path].target.title for lv in legacy}
            where = planes.pop() if len(planes) == 1 else "their 2024 aircraft"
            self.banner.set_title(f"{plural(len(legacy), 'livery', 'liveries')} in the old 2020 format "
                                  f"won't load in {where}")
            self.banner.set_button_label("Convert (Beta)")
            self.banner.set_revealed(True)
        elif core.sim_running():
            self.banner.set_title("MSFS is running: changes show up after you restart the sim")
            self.banner.set_button_label(None)
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)
    CATEGORY_ICONS = {"Aircraft": "mlm-airplane-symbolic", "Liveries": "mlm-applications-graphics-symbolic",
                      "Scenery": "mlm-mark-location-symbolic", "Utilities & Mods": "mlm-applications-utilities-symbolic"}
    STORE_ICONS = {"SCENERY": "mlm-mark-location-symbolic", "AIRCRAFT": "mlm-airplane-symbolic",
                   "LIVERY": "mlm-applications-graphics-symbolic"}
    HEALTH_ICONS = {"nested": "mlm-go-jump-symbolic", "layout": "mlm-list-symbolic",
                    "no-livery-cfg": "mlm-applications-graphics-symbolic",
                    "replaces": "mlm-applications-graphics-symbolic",
                    "no-aircraft": "mlm-airplane-symbolic", "aircraft-off": "mlm-airplane-symbolic",
                    "empty": "mlm-package-x-generic-symbolic", "not-package": "mlm-package-x-generic-symbolic",
                    "leftovers": "mlm-drive-harddisk-symbolic"}

    # ---------------- removal (undo / trash / delete permanently)

    def _confirm_removal(self, heading, body, do_remove):
        body += ("\n\nRemove moves it to the trash, and you can undo it right away. "
                 "Delete Permanently frees the space now and can't be undone.")
        dlg = Adw.AlertDialog(heading=heading, body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete Permanently")
        dlg.add_response("remove", "Remove")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_response_appearance("remove", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("remove")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            if resp == "remove":
                self._remove(do_remove, permanent=False)
            elif resp == "delete":
                self._confirm_delete(do_remove)
        dlg.connect("response", on_resp)
        dlg.present(self)

    def _confirm_delete(self, do_remove):
        dlg = Adw.AlertDialog(heading="Delete permanently?",
                              body="It won't go to the trash, and it can't be brought back. "
                                   "You'd have to download and install it again.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("delete", "Delete Permanently")
        dlg.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "delete" and self._remove(do_remove, permanent=True))
        dlg.present(self)

    def _remove(self, do_remove, permanent):
        try:
            r = do_remove()
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't remove: {e}")
            self.refresh()
            return
        self.refresh()
        if permanent:
            threading.Thread(target=self._finish_removal, args=(r, True), daemon=True).start()
            self.toast(f"Deleted {r.label} permanently")
            return
        self.pending_removals.append(r)
        t = Adw.Toast(title=GLib.markup_escape_text(f"Removed {r.label}"), button_label="Undo", timeout=10)
        t.undone = False

        def on_undo(*_):
            t.undone = True
            try:
                r.undo()
                self.pending_removals.remove(r)
                self.toast(f"Restored {r.label}")
            except (core.InstallError, OSError) as e:
                if isinstance(r, batch.Removed):
                    self._report("Couldn't undo everything", str(e))
                else:
                    self.toast(f"Couldn't undo: {e}")
            self.refresh()

        def on_dismissed(*_):
            if not t.undone and r in self.pending_removals:
                self.pending_removals.remove(r)
                threading.Thread(target=self._finish_removal, args=(r, False), daemon=True).start()
        t.connect("button-clicked", on_undo)
        t.connect("dismissed", on_dismissed)
        self.toasts.add_toast(t)

    def _finish_removal(self, r, permanent):
        try:
            r.finish(permanent=permanent)
        except (core.InstallError, OSError) as e:
            GLib.idle_add(self.toast, f"Couldn't finish removing {r.label}: {e}")

    def _on_close(self, *_):
        for r in list(self.pending_removals):
            try:
                r.finish()
            except (core.InstallError, OSError):
                pass   # left in the holding folder; trashed next start
        self.pending_removals.clear()
        return False

    def _busy(self):
        """An install, restore or other dialog is open, or the sim is still starting."""
        return self.get_visible_dialog() is not None or self.launching is not None

    def _check_updated(self):
        self.update_banner.set_revealed(not self._busy() and selfupdate.updated())

    def restart_app(self):
        if self._busy():
            return
        try:
            selfupdate.restart(APP_ID)
        except (OSError, subprocess.SubprocessError):
            self.toast("Couldn't restart: close the app and open it again")
            return
        self.close()        # as a normal close: pending removals are finished first

    def _watch_sim(self):
        self._check_updated()
        self.watch_update()
        if not getattr(self, "_legacy", None):
            self._update_banner()
        else:
            self._update_play()
        self._update_cache_button()
        return True

    # ---------------- profiles

    def _fill_profile_menu(self):
        menu = Gio.Menu()
        names = sorted(core.profiles(), key=str.lower)
        if names:
            sec = Gio.Menu()
            for n in names:
                item = Gio.MenuItem.new(n, None)
                item.set_action_and_target_value("win.apply-profile", GLib.Variant.new_string(n))
                sec.append_item(item)
            menu.append_section("Switch to", sec)
        menu.append("Save Current Setup as Profile…", "win.save-profile")
        if names:
            dels = Gio.Menu()
            for n in names:
                item = Gio.MenuItem.new(n, None)
                item.set_action_and_target_value("win.delete-profile", GLib.Variant.new_string(n))
                dels.append_item(item)
            menu.append_submenu("Delete Profile", dels)
        self.profile_btn.set_menu_model(menu)
        self.play_menu.remove_all()
        in_vr = Gio.Menu()
        in_vr.append("Launch in VR…", "win.launch-vr")
        self.play_menu.append_section(None, in_vr)
        sec = Gio.Menu()
        for n in names:
            item = Gio.MenuItem.new(n, None)
            item.set_action_and_target_value("win.launch-profile", GLib.Variant.new_string(n))
            sec.append_item(item)
        if not names:       # an item without an action shows greyed out
            sec.append("No profiles yet (Add-ons → Profiles)", "win.no-profile")
        self.play_menu.append_section("Start with profile", sec)

    def save_profile(self):
        if self.search_blocks("save a profile"):
            return
        dlg = Adw.AlertDialog(heading="Save profile",
                              body="Saves which add-ons are on and off right now. "
                                   "Add-ons installed later are left alone when you switch to it.")
        entry = Gtk.Entry(placeholder_text="e.g. Maddog flights", activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("save", "Save")
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")
        dlg.set_close_response("cancel")

        def on_resp(_d, resp):
            name = entry.get_text().strip()
            if resp != "save" or not name:
                return
            core.save_profile(name, self.packages)
            self._fill_profile_menu()
            self.toast(f"Saved profile “{name}”")
        dlg.connect("response", on_resp)
        dlg.present(self)

    def apply_profile(self, name):
        if self.search_blocks("switch profiles"):
            return
        try:
            changed, missing = core.apply_profile(name)
        except (core.InstallError, OSError) as e:
            self.toast(f"Couldn't switch profile: {e}")
            self.refresh()
            return
        msg = self._profile_message(name, changed, missing)
        if core.sim_running():
            msg += ". Restart MSFS to apply"
        self.toast(msg)
        self.refresh()

    def _profile_message(self, name, changed, missing):
        msg = f"Switched to “{name}”: {changed} add-on{'s' if changed != 1 else ''} changed"
        return msg + (f", {len(missing)} no longer installed" if missing else "")

    def delete_profile(self, name):
        core.delete_profile(name)
        self._fill_profile_menu()
        self.toast(f"Deleted profile “{name}”")

    # ---------------- actions

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=5))

    def on_add(self, *_):
        dlg = Gtk.FileDialog(title="Install liveries and add-ons", modal=True)
        f = Gtk.FileFilter(name="Downloads (.zip, .rar, .7z)")
        for pat in ("*.zip", "*.rar", "*.7z", "*.ZIP", "*.RAR", "*.7Z"):
            f.add_pattern(pat)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        dlg.set_default_filter(f)
        dl = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if dl:
            dlg.set_initial_folder(Gio.File.new_for_path(dl))

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            self.install([p for p in paths if p])
        dlg.open_multiple(self, None, done)

    def on_drop(self, _t, value, *_):
        self.stack.remove_css_class("drop-hint")
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if paths:
            self.install(paths)
        return True

    def install(self, paths):
        """Downloads go to the install dialog. A Windows installer (.exe/.msi) that was dropped or
        opened goes to the same confirmation as Run Windows Installer…: never installed as an add-on."""
        progs = [p for p in paths if p.lower().endswith(installers.INSTALLER_EXT)]
        rest = [p for p in paths if p not in progs]
        if progs:
            if core.sim_running():
                self.toast("Close MSFS first: installers change the sim's files")
            elif len(progs) > 1:
                self.toast("Drop one installer at a time")
            else:
                self._confirm_installer(progs[0])
        if rest:
            InstallDialog(self, rest).present(self)

    def confirm_remove(self, lv):
        self._confirm_removal(f"Remove {lv.name}?", f"From the package {lv.package}.",
                              lambda: core.remove(lv))

    def on_banner(self, *_):
        legacy = getattr(self, "_legacy", [])
        if self.searching():
            self.stack.set_visible_child_name("trouble")
        elif self.update_news():
            self.show_update()
        elif legacy:
            self.confirm_convert(legacy)

    def choose_community(self, then=None):
        dlg = Gtk.FileDialog(title="Choose the MSFS 2024 Community folder", modal=True)
        cur = core.community_path()
        if cur:
            dlg.set_initial_folder(Gio.File.new_for_path(cur))

        def done(d, res):
            try:
                folder = d.select_folder_finish(res)
            except GLib.Error:
                return
            path = folder.get_path()
            if path:
                self._picked_community(path, then)
        dlg.select_folder(self, None, done)

    def _picked_community(self, path, then=None):
        def use():
            core.save_settings(community_path=path)
            self.refresh()
            self.toast("Community folder set")
            if then:
                then()

        risk = core.folder_risk(path)
        shown = runlog.clean(path, runlog.private_names())
        if risk == "refuse":
            dlg = Adw.AlertDialog(heading="That folder can't be used",
                                  body=f"{shown}\n\nIt is your home folder, a whole drive, or a folder for your "
                                       "own files. Choose the Community folder inside the sim's Packages folder.")
            dlg.add_response("ok", "OK")
            dlg.present(self)
        elif os.path.basename(path.rstrip("/")).lower() != "community":
            self.toast("Pick the folder named Community (inside the sim's Packages folder)")
        elif risk:
            dlg = Adw.AlertDialog(heading="Use this folder?",
                                  body=f"{shown}\n\nThis Community folder isn't inside a sim Packages folder, so "
                                       "MSFS may not read it. The app installs add-ons into it, moves them out to "
                                       "switch them off, and creates its own folders next to it.")
            dlg.add_response("cancel", "Cancel")
            dlg.add_response("use", "Use This Folder")
            dlg.set_default_response("cancel")
            dlg.set_close_response("cancel")
            dlg.connect("response", lambda _d, r: r == "use" and use())
            dlg.present(self)
        else:
            use()

    def show_preferences(self):
        prefs = Adw.PreferencesDialog(title="Preferences")
        page = Adw.PreferencesPage()
        grp = Adw.PreferencesGroup(title="MSFS 2024 Community Folder",
                                   description="Found automatically from your Steam libraries "
                                               "(including Flatpak Steam and other drives). "
                                               "Set it by hand if your sim is installed somewhere unusual.")
        custom = core.load_settings().get("community_path")
        detected = core.detect_community_path()
        row = Adw.ActionRow(title="In use", subtitle=GLib.markup_escape_text(core.community_path() or "Not found"),
                            subtitle_selectable=True)
        row.add_prefix(Gtk.Image(icon_name="folder-symbolic"))
        grp.add(row)
        det = Adw.ActionRow(title="Detected",
                            subtitle=GLib.markup_escape_text(detected or "Nothing found automatically"))
        grp.add(det)
        if core.community_path():
            c24 = Adw.ActionRow(title="2024-only add-ons (Community2024, next to it)",
                                subtitle=GLib.markup_escape_text(core.community2024_path()),
                                subtitle_selectable=True)
            if not os.path.isdir(core.community2024_path()):
                c24.set_subtitle(GLib.markup_escape_text(core.community2024_path() + "  (not there yet)"))
            grp.add(c24)
        btns = Gtk.Box(spacing=12, halign=Gtk.Align.END, margin_top=12)
        reset = Gtk.Button(label="Use Detected", sensitive=bool(custom and detected))

        def on_reset(*_):
            core.save_settings(community_path=None)
            self.refresh()
            prefs.close()
            self.toast("Using the detected Community folder")
        reset.connect("clicked", on_reset)
        pick = Gtk.Button(label="Choose…")
        pick.add_css_class("suggested-action")
        pick.connect("clicked", lambda *_: (prefs.close(), self.choose_community()))
        btns.append(reset)
        btns.append(pick)
        grp.add(btns)
        page.add(grp)
        hold = Adw.PreferencesGroup(title="Disabled Add-ons",
                                    description="Switched-off packages wait here, next to Community, "
                                                "where MSFS doesn't load them. Ones from Community2024 "
                                                "wait in their own folder, so they go back there.")
        hold.add(Adw.ActionRow(title="Holding folder",
                               subtitle=GLib.markup_escape_text(core.disabled_path() if core.community_path() else "—"),
                               subtitle_selectable=True))
        if core.community_path():
            hold.add(Adw.ActionRow(title="For Community2024",
                                   subtitle=GLib.markup_escape_text(core.disabled_path(core.community2024_path())),
                                   subtitle_selectable=True))
        page.add(hold)
        old = Adw.PreferencesGroup(title="Previous Versions")
        keep = Adw.SwitchRow(title="Keep the old version when updating", active=previous.on_by_default(),
                             subtitle="Starts with the box ticked when an install replaces an add-on. Each kept "
                                      "version takes as much space as the add-on; the Storage tab lists them")
        keep.connect("notify::active", lambda r, _p: core.save_settings(keep_previous=r.get_active() or None))
        old.add(keep)
        page.add(old)
        prefs.add(page)
        prefs.present(self)

    def after_restore(self):
        """Settings, names and pictures may all have changed: show them."""
        size = core.load_settings().get("picture_size", "medium")
        set_picture_size(size)
        self.lookup_action("picture-size").set_state(GLib.Variant("s", size))
        for tg in getattr(self, "_size_switches", []):
            tg.set_active_name(size)
        THUMBS.cache.clear()
        self.refresh()

    def on_open_community(self, *_):
        Gtk.FileLauncher.new(Gio.File.new_for_path(core.community_path())).launch(self, None, None)

    def on_about(self, *_):
        about = Adw.AboutDialog(application_name="MSFS 24 Mod Manager", application_icon=APP_ID,
                                version=f"{__version__} (early build)", developer_name="Made with Claude",
                                comments="Install and manage MSFS 2024 liveries and add-ons on Linux, with full support "
                                         "for Fly the Maddog X liveries in every format.\n\n"
                                         "This is an early build (before 1.0). Expect rough edges, and "
                                         "please report problems.",
                                website=PROJECT_URL, issue_url=PROJECT_URL + "/issues",
                                license_type=Gtk.License.MIT_X11)
        about.present(self)



# ------------------------------------------------------------------ application

class App(Adw.Application):
    def __init__(self, screenshot=None, page=None):
        flags = Gio.ApplicationFlags.HANDLES_OPEN
        if screenshot:   # test runs must never talk to (or close) a copy the user has open
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.screenshot, self.page = screenshot, page
        self.pending = []
        if os.environ.get("MLM_UPDATE"):    # screenshot testing: "<before>><now>" or "waiting"
            before, _, now = os.environ["MLM_UPDATE"].rpartition(">")
            fake = simupdate.Status("1.9.37.0", "2026-12-17", True) if now == "waiting" else \
                simupdate.Status(now, "2026-12-27", False, before)
            simupdate.status = lambda: fake

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.set_accels_for_action("win.preferences", ["<Control>comma"])
        self.set_accels_for_action("win.help", ["F1"])
        self.set_accels_for_action("win.refresh", ["F5", "<Control>r"])
        self.set_accels_for_action("win.install", ["<Control>o"])
        self.set_accels_for_action("win.search", ["<Control>f"])
        self.set_accels_for_action("win.shortcuts", ["<Control>question", "<Control>slash"])
        for n in range(1, len(TABS) + 1):
            self.set_accels_for_action(f"win.tab-{n}", [f"<Control>{n}", f"<Control>KP_{n}"])
        theme = os.environ.get("MLM_THEME")   # screenshot testing: light|dark, this app only
        if theme in ("light", "dark"):
            Adw.StyleManager.get_default().set_color_scheme(
                Adw.ColorScheme.FORCE_LIGHT if theme == "light" else Adw.ColorScheme.FORCE_DARK)
        css = Gtk.CssProvider()
        css.load_from_data(CSS, -1)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        icons = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "icons")
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(icons)

    def do_activate(self):
        if not self.props.active_window and core.community_path():
            threading.Thread(target=core.finish_leftover_removals, daemon=True).start()
        win = self.props.active_window or Window(self)
        if os.environ.get("MLM_SIZE"):   # screenshot testing: window size, e.g. 700x700
            win.set_default_size(*map(int, os.environ["MLM_SIZE"].split("x")))
        win.present()
        if self.page == "maddog":         # the old Maddog X tab: its liveries
            win.stack.set_visible_child_name("all")
            win.select_livery_filter(core.MADDOG_AIRCRAFT)
        elif self.page:
            win.stack.set_visible_child_name(self.page)
        if os.environ.get("MLM_INSTALL_MENU"):  # screenshot testing: open the Install dropdown
            GLib.timeout_add(1200, lambda: (win.install_button.popup(), False)[1])
        if os.environ.get("MLM_VARIANT"):  # screenshot testing: a Maddog variant filter
            win.select_livery_filter(f"{core.MADDOG_AIRCRAFT}|{os.environ['MLM_VARIANT']}")
        if os.environ.get("MLM_ACTION"):  # screenshot testing: window actions (what shortcuts run)
            def act(names=os.environ["MLM_ACTION"].split(",")):
                for name in names:
                    win.activate_action(f"win.{name}", None)
                return False
            GLib.timeout_add(1500, act)
        if os.environ.get("MLM_CLEAR_CACHE"):  # screenshot testing: the confirmation (scratch sims only)
            GLib.timeout_add(1800, lambda: (win.confirm_clear_cache(), False)[1])
        if os.environ.get("MLM_VR"):  # screenshot testing: the dialog in this state (starts nothing)
            VrDialog._poll = lambda _self: False
            dlg = VrDialog(win)
            dlg.show_state(os.environ["MLM_VR"])
            dlg.option_group.set_visible(bool(os.environ.get("MLM_VR_OPTION")))
            dlg.present(win)
        if os.environ.get("MLM_VR_ASK"):  # screenshot testing: the question (don't answer it)
            win._ask_vr(None)
        if os.environ.get("MLM_PREFS"):  # screenshot testing
            win.show_preferences()
        if os.environ.get("MLM_MADDOG_SETTINGS"):  # screenshot testing
            win.show_maddog_settings()
        if os.environ.get("MLM_SCROLL_TO"):  # screenshot testing: scroll the visible page
            def scroll():
                page = win.stack.get_visible_child()
                sw = page.get_last_child() if isinstance(page, Gtk.Box) else None
                if isinstance(sw, Gtk.ScrolledWindow):
                    sw.get_vadjustment().set_value(float(os.environ["MLM_SCROLL_TO"]))
                return False
            GLib.timeout_add(1200, scroll)
        if os.environ.get("MLM_HELP"):  # screenshot testing: open Help at a page
            dlg = HelpDialog(win)
            dlg.present(win)
            dlg.listbox.select_row(dlg.listbox.get_row_at_index(int(os.environ["MLM_HELP"])))
        if os.environ.get("MLM_ADDON_FILTER"):  # screenshot testing: an Add-ons filter
            win.addon_filter = os.environ["MLM_ADDON_FILTER"]
            win._fill_addons()
        if os.environ.get("MLM_KEEP"):  # screenshot testing: Keep This One on a conflict (scratch sims only)
            want = os.environ["MLM_KEEP"]
            for c in win.conflicts:
                keep = next((x for x in c.packages + c.store if getattr(x, "name", "") == want
                             or getattr(x, "id", "") == want), None)
                if keep is not None:
                    win.keep_airport(c, keep)
                    break
        if os.environ.get("MLM_ADD_PROGRAM"):  # screenshot testing
            AddProgramDialog(win).present(win)
        if os.environ.get("MLM_PROGRAM_OPTIONS"):  # screenshot testing: start options for an .exe
            exe = os.environ["MLM_PROGRAM_OPTIONS"]
            suggested = companions.default_args(exe)
            ask_start_options(win, f"Add {os.path.splitext(os.path.basename(exe))[0]}?", "Add",
                              suggested, suggested, lambda _args: None)
        if os.environ.get("MLM_INSTALL"):  # screenshot testing: install a download (scratch sims only)
            GLib.timeout_add(500, lambda: (win.install([os.environ["MLM_INSTALL"]]), False)[1])
        if os.environ.get("MLM_KEEP_PROGRAM"):  # screenshot testing: the question only, nothing is kept
            GLib.timeout_add(500, lambda: (InstallerDialog.offer_keep(win, os.environ["MLM_KEEP_PROGRAM"]), False)[1])
        if os.environ.get("MLM_INSTALL_HELP"):  # screenshot testing: …then press its Help button
            def press():
                button = getattr(win.get_visible_dialog(), "help_button", None)
                if button:
                    button.emit("clicked")
                return False
            GLib.timeout_add(1800, press)
        if os.environ.get("MLM_FAILURE"):  # screenshot testing: a really failing host program
            def fail():
                cmd = installers.host_cmd(["sh", "-c", 'echo "Starting the program in $HOME/Example"; '
                                                       'echo "error: a library is missing" >&2; exit 3'])
                win.watch_start("Example Program", runlog.start(cmd))
                return False
            GLib.timeout_add(500, fail)
        if os.environ.get("MLM_UPDATED"):  # screenshot testing: the restart banner
            win._check_updated()
        if os.environ.get("MLM_CHOOSE_FOLDER"):  # screenshot testing: as if picked in the chooser
            win._picked_community(os.environ["MLM_CHOOSE_FOLDER"])
        if os.environ.get("MLM_REVIEW"):  # screenshot testing: scripts|programs|aircraft|both|off
            from .installdialog import review_dialog
            kind = os.environ["MLM_REVIEW"]
            rv = core.Review("Toolbar_Pushback_v1.2.zip")
            if kind in ("scripts", "both"):
                rv.scripts = ["!ENABLE_INTERACTIVE_AUDIO.bat"]
            if kind == "programs":
                rv.scripts, rv.programs = ["install.bat"], ["setup.exe", "tools/helper.dll"]
            if kind in ("aircraft", "both"):
                rv.aircraft = [("Example livery pack", "ExampleJet", "missing", "")]
            if kind == "off":
                rv.aircraft = [("Example livery pack", "ExampleJet", "off", "/x")]
            review_dialog(win, rv)
        if os.environ.get("MLM_CONFIRM_INSTALLER"):  # screenshot testing: the installer confirmation
            fake = os.environ.get("MLM_FAKE_SIGNATURE")   # valid|untrusted|altered|unsigned: no real check
            if fake:
                from . import signature
                signature.check = lambda p, _f=fake: signature.Result(_f, "Example Software Ltd" if _f in
                                                                      ("valid", "untrusted") else "")
            win._confirm_installer(os.environ["MLM_CONFIRM_INSTALLER"])
        if os.environ.get("MLM_BACK_UP"):  # screenshot testing: a path saves a backup there
            dlg = BackupDialog(win)
            dlg.present(win)
            if os.environ["MLM_BACK_UP"].startswith("/"):
                GLib.timeout_add(1200, lambda: (dlg.save(os.environ["MLM_BACK_UP"]), False)[1])
        if os.environ.get("MLM_RESTORE"):  # screenshot testing: the dialog, for a backup's path its contents
            path = os.environ["MLM_RESTORE"]
            dlg = RestoreDialog(win, path if path.startswith("/") else None)
            dlg.present(win)
            if os.environ.get("MLM_RESTORE_NOW"):  # "ask" (confirmation) or, on a scratch sim, "go"
                go = os.environ["MLM_RESTORE_NOW"] == "go"
                GLib.timeout_add(1500, lambda: (dlg.restore(dlg.chosen()) if go else dlg.confirm(), False)[1])
        if os.environ.get("MLM_CONTROLS"):  # screenshot testing: show|note|compare:<layout file>, or a copy's path
            win.controls_for_screenshot(os.environ["MLM_CONTROLS"])
        if os.environ.get("MLM_THROTTLE"):  # screenshot testing: a controller's name part, then maybe =demo, =bad or =save (with MLM_ROAMING)
            win.throttle_for_screenshot(os.environ["MLM_THROTTLE"])
        if os.environ.get("MLM_CHECKUP"):  # screenshot testing: a controller's name part, then maybe =<test key> or =name or =button
            win.checkup_for_screenshot(os.environ["MLM_CHECKUP"])
        if os.environ.get("MLM_FIND"):  # screenshot testing: "ask", or on a scratch sim answers such as "ynn" ("-": none yet)
            # with MLM_SCRATCH=<its Community folder>, so it can never move real add-ons
            if os.environ["MLM_FIND"] in ("ask", "flight"):
                win.ask_search(os.environ["MLM_FIND"] == "flight")
            elif os.environ.get("MLM_SCRATCH") == core.community_path():
                culprit.start(culprit.plan(win.packages, win.liveries, update=os.environ.get("MLM_FLIGHT")))
                *first, last = os.environ["MLM_FIND"]
                for a in first:
                    culprit.answer(culprit.load(), a == "y")
                if last == "-":
                    win.refresh()
                else:                               # the last one the way a click does it
                    win._search_do(lambda: culprit.answer(culprit.load(), last == "y"), "Answered")
        if os.environ.get("MLM_HISTORY"):  # screenshot testing: What Changed (1, or words to search for)
            dlg = HistoryDialog(win)
            dlg.present(win)
            if os.environ["MLM_HISTORY"] != "1":
                dlg.search.set_text(os.environ["MLM_HISTORY"])
        if os.environ.get("MLM_PREVIOUS"):  # screenshot testing: the kept versions (1), or Go Back's question
            what = os.environ["MLM_PREVIOUS"]
            if not what.startswith("go:"):
                win.show_previous() if what == "1" else win.confirm_go_back(what)
            elif os.environ.get("MLM_SCRATCH") == core.community_path():
                win._go_back(win.previous[what[3:]])
        if os.environ.get("MLM_RENAME"):  # screenshot testing: rename dialog for a package
            win.rename(names.for_package(next(p for p in win.packages if p.name == os.environ["MLM_RENAME"])))
        if os.environ.get("MLM_JUMP"):  # screenshot testing: jump from Storage to a package
            GLib.timeout_add(1500, lambda: (win.jump_to_package(os.environ["MLM_JUMP"]), False)[1])
        if os.environ.get("MLM_SEARCH"):  # screenshot testing: type into every tab's search
            for e in (win.all_search, win.aircraft_search, win.addon_search, win.storage_search, win.control_search):
                e.set_text(os.environ["MLM_SEARCH"])
        if os.environ.get("MLM_AIRCRAFT_PICTURE"):  # screenshot testing
            win.change_aircraft_picture(next(p for p in win.packages if p.name == os.environ["MLM_AIRCRAFT_PICTURE"]))
        if os.environ.get("MLM_PICTURE"):  # screenshot testing
            lv = next(lv for lv in win.liveries if lv.registration == os.environ["MLM_PICTURE"])
            win.change_picture(lv)
        if os.environ.get("MLM_REMOVE_DIALOG"):  # screenshot testing
            p = next(p for p in win.packages if p.name == os.environ["MLM_REMOVE_DIALOG"])
            win.confirm_remove_addon(p)
        if os.environ.get("MLM_AIRCRAFT"):  # screenshot testing
            win.select_livery_filter(os.environ["MLM_AIRCRAFT"])
        if os.environ.get("MLM_SELECT"):  # screenshot testing: select mode, <n> ticked or "all"
            GLib.timeout_add(1500, lambda: (win.select_for_screenshot(
                os.environ["MLM_SELECT"], bool(os.environ.get("MLM_SELECT_ASK"))), False)[1])
        if self.pending:
            win.install(self.pending)
            self.pending = []
        if self.screenshot:
            GLib.timeout_add(int(os.environ.get("MLM_SHOT_DELAY_MS", "2500")), self._shoot, win)

    def do_open(self, files, _n, _hint):
        self.pending = [f.get_path() for f in files if f.get_path()]
        self.do_activate()

    def _shoot(self, win):
        paintable = Gtk.WidgetPaintable.new(win)
        w, h = win.get_width(), win.get_height()
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node:
            tex = win.get_renderer().render_texture(node, None)
            tex.save_to_png(self.screenshot)
            print("screenshot:", self.screenshot)
        self.quit()
        return False


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    shot = page = None
    if "--screenshot" in argv:
        i = argv.index("--screenshot")
        shot = argv[i + 1]
        del argv[i:i + 2]
    if "--page" in argv:
        i = argv.index("--page")
        page = argv[i + 1]
        del argv[i:i + 2]
    return App(screenshot=shot, page=page).run(argv)
