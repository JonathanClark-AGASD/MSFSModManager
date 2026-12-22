"""Select mode on the Aircraft, Liveries and Add-ons tabs (mixin for Window)."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from . import batch  # noqa: E402
from . import core  # noqa: E402

PAGES = ("aircraft", "all", "addons")


class _Pick:
    def __init__(self, row, item, check, parent):
        self.row, self.item, self.check, self.parent = row, item, check, parent
        self.children = []

    def shown(self):
        if self.parent is not None:
            return self.row.get_visible() and self.parent.shown()
        w = self.row
        while w is not None:
            if not w.get_visible():
                return False
            w = w.get_parent()
        return True

    def whole(self):
        """Shown with everything in it: a pack with liveries filtered out isn't."""
        return self.shown() and all(c.row.get_visible() for c in self.children)


class SelectMixin:
    def _init_select(self):
        self.selecting = False
        self.selected = set()
        self._picks = {p: {} for p in PAGES}
        self._hidden = {p: [] for p in PAGES}      # buttons hidden while selecting
        self._select_toggles = []
        self._syncing = False

    def _select_toggle(self):
        b = Gtk.ToggleButton(label="Select", valign=Gtk.Align.START,
                             tooltip_text="Switch on, switch off or remove several at once")
        b.connect("toggled", lambda b: self._syncing or self.set_selecting(b.get_active()))
        self._select_toggles.append(b)
        return b

    def _build_select_bar(self):
        bar = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=18, margin_end=18)
        self.select_count = Gtk.Label(xalign=0, hexpand=True, wrap=True, width_chars=12)
        bar.append(self.select_count)
        buttons = Adw.WrapBox(child_spacing=6, line_spacing=6, align=1, valign=Gtk.Align.CENTER, hexpand=True)

        def button(label, fn, css=None):
            b = Gtk.Button(label=label)
            if css:
                b.add_css_class(css)
            b.connect("clicked", lambda *_: fn())
            buttons.append(b)
            return b

        button("Select All", self.select_all)
        self.select_on = button("Switch On", lambda: self.switch_selected(True))
        self.select_off = button("Switch Off", lambda: self.switch_selected(False))
        self.select_remove = button("Remove…", self.remove_selected, "destructive-action")
        button("Cancel", lambda: self.set_selecting(False))
        bar.append(buttons)
        self.select_bar = bar
        bar.set_visible(False)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._select_key)
        self.add_controller(keys)
        self.stack.connect("notify::visible-child-name", lambda *_: self.selecting and self.set_selecting(False))
        return bar

    def _select_key(self, _c, key, *_):
        if key == Gdk.KEY_Escape and self.selecting and self.get_visible_dialog() is None:
            self.set_selecting(False)
            return True
        return False

    def set_selecting(self, on):
        self.selecting = on
        self.selected.clear()
        self._syncing = True
        for b in self._select_toggles:
            b.set_active(on)
        self._syncing = False
        self.select_bar.set_visible(on)
        for page in PAGES:
            self._decorate(page)

    # ---------------- rows

    def _reset_picks(self, page):
        self._picks[page], self._hidden[page] = {}, []

    def _pickable(self, page, row, item, parent=None):
        """Give row a checkbox (hidden until select mode) that ticks item."""
        check = Gtk.CheckButton(visible=False, valign=Gtk.Align.CENTER, tooltip_text="Select " + item.label)
        row.add_prefix(check)
        pick = _Pick(row, item, check, self._picks[page].get(parent))
        if pick.parent is not None:
            pick.parent.children.append(pick)
        self._picks[page][item.key] = pick
        check.connect("toggled", self._on_tick, item.key)

    def _picks_filled(self, page):
        """A tab's list was rebuilt."""
        if self.selecting and page == self.stack.get_visible_child_name():
            self.selected &= set(self._picks[page])
            self._decorate(page)

    def _rows_filtered(self, page):
        """The search or side menu changed: nothing that's no longer shown stays selected."""
        if self.selecting and page == self.stack.get_visible_child_name():
            picks = self._picks[page]
            self.selected = {k for k in self.selected if k in picks and picks[k].whole()}
            self._sync_select()

    def _unpickable(self, page):
        """Rows and groups with nothing to select: inactive while selecting."""
        if page == "aircraft":
            return [r for _, r in getattr(self, "_aircraft_rows", []) if r.kind != "addon"]
        if page == "addons":
            out, w = [], self.addon_box.get_first_child()
            while w is not None:
                if getattr(w, "category", None) not in core.CATEGORY_ORDER:
                    out.append(w)
                w = w.get_next_sibling()
            return out
        rows = []
        for grp in getattr(self, "_groups", []):
            for row in grp.rows:
                rows.append(row)
                rows += getattr(row, "children", [])
        picked = {p.row for p in self._picks[page].values()}
        return [r for r in rows if r not in picked and not hasattr(r, "package")]

    def _decorate(self, page):
        on = self.selecting and page == self.stack.get_visible_child_name()
        for w in self._hidden[page]:
            w.set_visible(True)
        self._hidden[page] = []
        for pick in self._picks[page].values():
            pick.check.set_visible(on)
            if isinstance(pick.row, Adw.ActionRow):        # a pack row still opens on click
                pick.row.set_activatable_widget(pick.check if on else None)
                pick.row.set_activatable(on)
            if on:
                self._hide_buttons(pick.row, self._hidden[page])
        for w in self._unpickable(page):
            w.set_sensitive(not on)
            if on:
                self._hide_buttons(w, self._hidden[page])
        if on:
            self._sync_select()

    def _hide_buttons(self, widget, hidden):
        child = widget.get_first_child()
        while child is not None:
            if isinstance(child, (Gtk.Button, Gtk.Switch, Gtk.MenuButton)):
                if child.get_visible():
                    child.set_visible(False)
                    hidden.append(child)
            else:
                self._hide_buttons(child, hidden)
            child = child.get_next_sibling()

    def _on_tick(self, check, key):
        if not self._syncing:
            (self.selected.add if check.get_active() else self.selected.discard)(key)
            self._sync_select()

    def _selected_items(self):
        picks = self._picks.get(self.stack.get_visible_child_name(), {})
        return batch.dedupe([p.item for k, p in picks.items() if k in self.selected])

    def _sync_select(self):
        self._syncing = True
        for key, pick in self._picks.get(self.stack.get_visible_child_name(), {}).items():
            covered = pick.parent is not None and pick.parent.item.key in self.selected
            pick.check.set_active(covered or key in self.selected)
            pick.check.set_sensitive(not covered)
        self._syncing = False
        items = self._selected_items()
        size = sum(i.size for i in items)
        self.select_count.set_label(f"{len(items)} selected" + (f" · {core.human_size(size)}" if size else ""))
        self.select_on.set_sensitive(bool(batch.switchable(items, True)))
        self.select_off.set_sensitive(bool(batch.switchable(items, False)))
        self.select_remove.set_sensitive(bool(items))

    def select_all(self):
        picks = self._picks.get(self.stack.get_visible_child_name(), {})
        for key, pick in picks.items():
            if pick.whole() and not (pick.parent is not None and pick.parent.whole()):
                self.selected.add(key)
        self._sync_select()

    # ---------------- actions

    def _report(self, heading, text):
        dlg = Adw.AlertDialog(heading=heading, body=text)
        dlg.add_response("ok", "OK")
        dlg.present(self)

    def switch_selected(self, state):
        res = batch.switch(self._selected_items(), state)
        self.set_selecting(False)
        self.refresh()
        word = "on" if state else "off"
        if res.failed:
            self._report(f"Some couldn't be switched {word}", batch.describe(res.failed))
        if not res.done:
            return
        what = res.done[0][0].title if len(res.done) == 1 else f"{len(res.done)} add-ons"
        msg = f"{'Enabled' if state else 'Disabled'} {what}"
        if core.sim_running():
            msg += ". Restart MSFS to apply"
        t = Adw.Toast(title=GLib.markup_escape_text(msg), button_label="Undo", timeout=10)

        def on_undo(*_):
            failed = res.undo()
            self.refresh()
            if failed:
                self._report("Couldn't undo everything", batch.describe(failed))
            else:
                self.toast("Undone")
        t.connect("button-clicked", on_undo)
        self.toasts.add_toast(t)

    def remove_selected(self):
        items = self._selected_items()
        if not items:
            return
        body = f"{batch.name_list(items)}\n\nTotal size: {core.human_size(sum(i.size for i in items))}"
        if any(i.livery is None and i.package.category == "Aircraft" for i in items):
            body += "\n\nThis removes the aircraft themselves. To stop loading one, switch it off instead."
        if any(i.livery is None and i.package.liveries > 1 and i.package.category == "Liveries" for i in items):
            body += "\n\nA pack is removed whole, with all its liveries."

        def do_remove():
            res = batch.remove(items)
            self.set_selecting(False)
            if res.failed:
                self._report("Some items weren't removed", batch.describe(res.failed))
            if not res.removals:
                self.refresh()
                raise core.InstallError("nothing was removed")
            return res

        head = f"Remove {items[0].label}?" if len(items) == 1 else f"Remove {len(items)} items?"
        self._confirm_removal(head, body, do_remove)

    # ---------------- screenshot testing

    def select_for_screenshot(self, what, ask=False):
        self.set_selecting(True)
        if what == "all":
            self.select_all()
        else:
            shown = [k for k, p in self._picks[self.stack.get_visible_child_name()].items()
                     if p.parent is None and p.whole()]
            self.selected.update(shown[:int(what)])
            self._sync_select()
        if ask:
            self.remove_selected()
