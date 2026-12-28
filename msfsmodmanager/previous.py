"""The version of an add-on that was there before its last update, kept so it can be put back.

Optional, off unless asked for: a kept copy takes as much space as the add-on. There's never more
than one per add-on. Copies wait next to Community (same drive, so keeping and going back are
instant), in .mlm-previous/Community or .mlm-previous/Community2024, under the add-on's own name.
Nothing else is recorded: what a copy is can be read from the copy.
"""
import os
import time
from dataclasses import dataclass

from . import core, history

FOLDER = ".mlm-previous"


@dataclass
class Copy:
    name: str          # the package folder's name
    path: str
    title: str
    version: str
    size: int
    kept: str          # the date it was kept
    only2024: bool = False
    files: str = ""    # the date of its newest file


def on_by_default():
    return core.load_settings().get("keep_previous") is True


def _home(community):
    return os.path.join(os.path.dirname(community.rstrip("/")), FOLDER)


def _slot(pkg, community):
    """Where the kept copy of the add-on at `pkg` goes."""
    c24 = core.is_2024_folder(os.path.dirname(pkg.rstrip("/")))
    return os.path.join(_home(community), core.COMMUNITY2024 if c24 else "Community", os.path.basename(pkg.rstrip("/")))


def _paths(name, community):
    paths = (os.path.join(_home(community), f, name) for f in ("Community", core.COMMUNITY2024))
    return [p for p in paths if os.path.isdir(p)]


def copies(community=None):
    """{package name: Copy}"""
    community = community or core.community_path()
    out = {}
    if not community:
        return out
    for folder in ("Community", core.COMMUNITY2024):
        base = os.path.join(_home(community), folder)
        try:
            names = sorted(os.listdir(base), key=str.lower)
        except OSError:
            continue
        for name in names:
            path = os.path.join(base, name)
            m = core.read_json(os.path.join(path, "manifest.json"))
            if name.startswith(".") or name in out or not isinstance(m, dict):
                continue
            # moving a folder updates its change time, not its file dates
            kept = time.strftime("%Y-%m-%d", time.localtime(os.stat(path).st_ctime))
            out[name] = Copy(name, path, str(m.get("title") or name).strip(), core.package_version(path),
                             core._layout_size(path), kept, folder == core.COMMUNITY2024, files_date(path))
    return out


def _files(pkg):
    out = {}
    for d, _, files in os.walk(pkg):
        for f in files:
            if f.lower() not in ("layout.json", "manifest.json"):     # the app may have changed these
                full = os.path.join(d, f)
                out[os.path.relpath(full, pkg)] = os.lstat(full).st_size
    return out


def _sample(path, size, part=1 << 16):
    """All of a small file, and pieces of a large one: enough to tell two builds apart quickly."""
    with open(path, "rb") as fh:
        if size <= 1 << 20:
            return fh.read()
        out = []
        for at in (0, size // 3, 2 * size // 3, size - part):
            fh.seek(at)
            out.append(fh.read(part))
        return b"".join(out)


def alike(a, b):
    """Whether two copies of an add-on are the same. Not every author raises the version number."""
    if core.package_version(a) != core.package_version(b):
        return False
    files = _files(a)
    if files != _files(b):
        return False
    try:
        return all(_sample(os.path.join(a, f), n) == _sample(os.path.join(b, f), n) for f, n in files.items())
    except OSError:
        return False


def files_date(pkg):
    """The date of the newest file in an add-on, as its file list has it, or ""."""
    lay = core.read_json(os.path.join(pkg, "layout.json"))
    newest = 0
    for e in lay["content"] if isinstance(lay, dict) and isinstance(lay.get("content"), list) else []:
        when = e.get("date") if isinstance(e, dict) else 0
        if isinstance(when, int) and not isinstance(when, bool):
            newest = max(newest, when)
    t = newest / 10_000_000 - 11644473600                    # counted from 1601
    # some authors leave placeholders, far in the past or the future
    return time.strftime("%Y-%m-%d", time.localtime(t)) if 1_500_000_000 < t < time.time() + 86400 else ""


def keep(pkg, new, community, log=lambda m: None):
    """Move the add-on at `pkg` out of the way as its kept copy, before `new` takes its place.
    Returns where it went, or "" when there's nothing worth keeping (the caller replaces it as
    usual). An older kept copy goes to the trash."""
    if os.path.islink(pkg):
        log("  It's a link to a folder elsewhere, so there's no old version to keep")
        return ""
    if alike(pkg, new):         # reinstalling the same thing mustn't push out a real older version
        log("  It's the same as the new one, so it isn't kept")
        return ""
    slot = _slot(pkg, community)
    for older in _paths(os.path.basename(slot), community):
        core.trash(older)
    try:
        os.makedirs(os.path.dirname(slot), exist_ok=True)
        os.rename(pkg, slot)
    except OSError as e:
        raise core.InstallError(f"the old version couldn't be kept ({e.strerror}), so nothing was replaced")
    version = core.package_version(slot)
    log(f"  Kept the old version{f' (v{version})' if version else ''}: Go Back puts it back")
    return slot


def go_back(name, community=None):
    """Put the kept copy back, where the add-on is now (on or off); the one that was there becomes
    the kept copy, so this can be done again the other way. Returns where the add-on is."""
    community = community or core.community_path()
    if core.sim_running():
        raise core.InstallError("close MSFS first")
    history.because("Go Back", "version", "added")
    found = _paths(name, community)
    if not found:
        raise core.InstallError("there's no previous version kept")
    old, now = found[0], core.find_package(name, community)
    if not now:                                  # removed since: it goes back switched on
        folder = os.path.basename(os.path.dirname(old))
        now = os.path.join(core.community2024_path(community) if folder == core.COMMUNITY2024 else community, name)
        os.makedirs(os.path.dirname(now), exist_ok=True)
        os.rename(old, now)
        return now
    if os.path.islink(now):
        raise core.InstallError("the add-on is a link to a folder elsewhere")
    if core.package_version(old) == core.package_version(now):
        history.tell(name, "back")               # nothing else would show that it changed
    slot = _slot(now, community)
    staged = os.path.join(os.path.dirname(now), f".mlm-staging-{name}")
    os.makedirs(os.path.dirname(slot), exist_ok=True)
    os.rename(old, staged)
    try:
        os.rename(now, slot)
        try:
            os.rename(staged, now)
        except OSError:
            os.rename(slot, now)
            raise
    except OSError:
        history.tell(name, None)
        os.rename(staged, old)
        raise
    return now


def remove(items, community=None):
    """Remove kept copies (undoable; see core.Removal)."""
    what = f"the previous version of {items[0].title}" if len(items) == 1 else f"{len(items)} previous versions"
    return core._hold([c.path for c in items], community or core.community_path(), what)
