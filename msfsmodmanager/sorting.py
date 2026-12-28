"""Sort orders for the add-on lists, and when each add-on arrived (no GTK).

Two settings, both keyed by package folder name, so switching an add-on off and on, renaming it or
undoing a removal keeps its date:
  "installed": when this app installed it (what the "New" tag goes by; backed up);
  "seen": for anything else, the folder's date the first time the app saw it.
"""
import os
import time

from . import core

MODES = (("default", "Default order"), ("name", "Name"), ("size", "Largest first"), ("date", "Newest first"))
NEW_DAYS = 7


def _times(settings, key):
    got = settings.get(key)
    got = got if isinstance(got, dict) else {}
    return {n: t for n, t in got.items() if isinstance(t, (int, float))}


def record(names, when=None):
    """These package folders were just installed."""
    when = int(time.time() if when is None else when)
    got = _times(core.load_settings(), "installed")
    got.update({os.path.basename(n.rstrip("/")): when for n in names if n})
    core.save_settings(installed=got)


def installed():
    """{package folder: when this app installed it}."""
    return _times(core.load_settings(), "installed")


def carry(old, new):
    """A package took another's place under a new folder name (convert, revert): same date."""
    old, new = (os.path.basename(x.rstrip("/")) for x in (old, new))
    if old == new:
        return
    s = core.load_settings()
    changes = {}
    for key in ("installed", "seen"):
        got = _times(s, key)
        if old in got:
            got[new] = got[old]
            changes[key] = got
        elif got.pop(new, None) is not None:
            changes[key] = got
    if changes:
        core.save_settings(**changes)


def note(packages):
    """Keep the folder's date of anything not seen before, before a rename or a picture changes it."""
    s = core.load_settings()
    installed, seen = _times(s, "installed"), _times(s, "seen")
    found = {}
    for p in packages:
        if p.name not in seen and p.name not in installed:
            try:
                found[p.name] = int(os.stat(p.path).st_mtime)
            except OSError:
                pass
    if found:
        core.save_settings(seen={**seen, **found})


def dates():
    """{package folder: when it arrived}."""
    s = core.load_settings()
    return {**_times(s, "seen"), **_times(s, "installed")}


def new_names(now=None):
    """Packages this app installed in the last NEW_DAYS days."""
    now = time.time() if now is None else now
    # a date up to a day ahead still counts, for a clock that was set back
    return {n for n, t in _times(core.load_settings(), "installed").items()
            if -86400 <= now - t < NEW_DAYS * 86400}


def folders(community=None):
    """Names of the package folders there are now."""
    out = set()
    for folder, _ in core.addon_folders(community):
        try:
            out |= {n for n in os.listdir(folder)
                    if not n.startswith(".") and os.path.isfile(os.path.join(folder, n, "manifest.json"))}
        except OSError:
            continue
    return out


def ordered(items, mode, name, size, date):
    """items in the chosen order; "default" leaves them as they came. name, size and date are
    functions of an item."""
    if mode == "name":
        return sorted(items, key=lambda x: name(x).lower())
    if mode == "size":
        return sorted(items, key=lambda x: (-(size(x) or 0), name(x).lower()))
    if mode == "date":
        return sorted(items, key=lambda x: (-(date(x) or 0), name(x).lower()))
    return list(items)
