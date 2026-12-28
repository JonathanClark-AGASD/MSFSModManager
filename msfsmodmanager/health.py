"""Health check: read-only checks of Community and Community2024 for the usual reasons an add-on
doesn't show up in the sim. check() only looks; a Problem's fix() changes things (the app runs it
only while the sim is closed).

A fix returns one of:
  * a core.Removal   - the app treats it like any removal (Undo toast, then to the trash);
  * a callable       - calling it undoes the fix;
  * None             - nothing to undo (e.g. leftovers sent straight to the desktop trash).
"""
import glob
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field

from . import core

# files an author may leave out of layout.json without harm: the sim never reads them
DOC_EXT = {".txt", ".md", ".pdf", ".rtf", ".htm", ".html", ".url", ".doc", ".docx", ".odt"}
WORK_GRACE = 3600            # .mlm-work folders younger than this may belong to an install in progress


@dataclass
class Problem:
    kind: str                # nested, layout, no-livery-cfg, replaces, no-aircraft, aircraft-off, empty, not-package, leftovers
    title: str               # plain-language headline
    detail: str              # one or two sentences: what it means, what the fix does
    packages: list = field(default_factory=list)   # folder names shown with it
    paths: list = field(default_factory=list)      # the folders it is about
    fix_label: str = ""      # button text; "" = nothing the app can fix
    fix: object = None       # callable, see the module docstring
    confirm: bool = False    # ask before fixing (the fix removes something that isn't obviously junk)


def _plural(n, word, many=None):
    return f"{n} {word if n == 1 else (many or word + 's')}"


# ---------------------------------------------------------------- folders


def _files_under(path):
    for _d, _, files in os.walk(path):
        if files:
            return True
    return False


def _nested_packages(folder, depth=2):
    """Packages (folders holding manifest.json) inside a folder that isn't one, up to `depth` down."""
    found = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return found
    for n in names:
        p = os.path.join(folder, n)
        if not os.path.isdir(p) or n.startswith("."):
            continue
        if os.path.isfile(os.path.join(p, "manifest.json")):
            found.append(p)
        elif depth > 1:
            found += _nested_packages(p, depth - 1)
    return found


def move_up(wrapper, packages):
    """Move packages found inside `wrapper` up into the folder that holds `wrapper`; empty folders
    left behind go. Returns a callable that puts everything back."""
    home = os.path.dirname(wrapper.rstrip("/"))
    names = [os.path.basename(p) for p in packages]
    for n in names:
        if os.path.exists(os.path.join(home, n)) and os.path.join(home, n) != wrapper:
            raise core.InstallError(f"a package named {n} is already installed")
    if len(set(names)) != len(names):
        raise core.InstallError("these packages have the same name")
    moves = []      # (from, to), in order
    if os.path.basename(wrapper) in names:
        # Community/X/X/manifest.json: step the wrapper aside first
        aside = tempfile.mkdtemp(prefix=".mlm-nest-", dir=home)
        os.rmdir(aside)
        os.rename(wrapper, aside)
        moves.append((wrapper, aside))
        packages = [aside + p[len(wrapper):] for p in packages]
        wrapper = aside
    for p in packages:
        dest = os.path.join(home, os.path.basename(p))
        os.rename(p, dest)
        moves.append((p, dest))
    removed = []    # empty folders left behind, deepest first
    for d, dirs, files in os.walk(wrapper, topdown=False):
        if not files and not os.listdir(d):
            os.rmdir(d)
            removed.append(d)

    def undo():
        for d in reversed(removed):
            os.makedirs(d, exist_ok=True)
        for src, dst in reversed(moves):
            if os.path.exists(src):
                raise core.InstallError(f"something new is already at {os.path.basename(src)}")
            os.makedirs(os.path.dirname(src), exist_ok=True)
            os.rename(dst, src)
    return undo


def _check_folders(folder, community):
    out = []
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return out
    where = os.path.basename(folder.rstrip("/"))
    for n in names:
        p = os.path.join(folder, n)
        if n.startswith(".") or not os.path.isdir(p) or os.path.isfile(os.path.join(p, "manifest.json")):
            continue
        inner = _nested_packages(p)
        if inner:
            rel = [os.path.relpath(i, folder) for i in inner]
            clash = [os.path.basename(i) for i in inner
                     if os.path.basename(i) != n and os.path.exists(os.path.join(folder, os.path.basename(i)))]
            detail = (f"The sim only finds packages directly in {where}, so it can't see "
                      + ("these: " if len(rel) > 1 else "this: ") + ", ".join(f"{where}/{r}" for r in rel) + ". ")
            if clash:
                detail += f"A package named {clash[0]} is already installed, so it can't be moved up here."
            else:
                detail += "Move Up puts " + ("them" if len(rel) > 1 else "it") + f" directly in {where}."
            out.append(Problem(
                "nested", f"{n}: package{'s' if len(inner) > 1 else ''} one folder too deep", detail,
                packages=[os.path.basename(i) for i in inner], paths=[p],
                fix_label="" if clash else "Move Up",
                fix=None if clash else (lambda p=p, inner=inner: move_up(p, inner))))
        elif not _files_under(p):
            out.append(Problem(
                "empty", f"{n}: empty folder", f"An empty folder in {where}. The sim ignores it; Remove tidies it away.",
                packages=[n], paths=[p], fix_label="Remove",
                fix=lambda p=p, n=n: core._hold([p], community, n)))
        else:
            out.append(Problem(
                "not-package", f"{n}: not an add-on",
                f"This folder in {where} has no manifest.json, so the sim skips it. It may be a readme "
                "or a download that wasn't unpacked properly. Remove sends it to the trash.",
                packages=[n], paths=[p], fix_label="Remove", confirm=True,
                fix=lambda p=p, n=n: core._hold([p], community, n)))
    return out


# ---------------------------------------------------------------- layout.json


def layout_issues(pkg):
    """(missing, unlisted, wrong size) file lists for a package's layout.json, compared the way the
    sim does on Windows: ignoring upper/lower case. Files the sim never reads (readmes, docs, loose
    files at the package root) may be left out. None if layout.json is missing or unreadable."""
    found = core.layout_compare(pkg)
    if found is None:
        return None
    missing, unlisted, wrong = found
    unlisted = [r for r in unlisted if "/" in r and os.path.splitext(r)[1].lower() not in DOC_EXT]
    return missing, unlisted, wrong


def rebuild_layout(pkg):
    """Write layout.json from the files really there (core.write_layout). Returns an undo callable
    that restores the old layout.json and manifest.json."""
    saved = {}
    for name in ("layout.json", "manifest.json"):
        path = os.path.join(pkg, name)
        try:
            with open(path, "rb") as fh:
                saved[name] = fh.read()
        except OSError:
            saved[name] = None
    core.write_layout(pkg)

    def undo():
        for name, data in saved.items():
            path = os.path.join(pkg, name)
            if data is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                with open(path, "wb") as fh:
                    fh.write(data)
    return undo


def _check_layout(folder):
    out = []
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return out
    for n in names:
        pkg = os.path.join(folder, n)
        if n.startswith(".") or not os.path.isfile(os.path.join(pkg, "manifest.json")):
            continue
        has_file = os.path.isfile(os.path.join(pkg, "layout.json"))
        issues = layout_issues(pkg)
        if issues is None:
            title = f"{n}: {'broken' if has_file else 'no'} file list (layout.json)"
            detail = ("The sim loads only the files layout.json lists, so it sees nothing of this add-on. "
                      if not has_file else
                      "layout.json can't be read, so the sim may see none of this add-on's files. ")
        else:
            missing, unlisted, wrong = issues
            if not (missing or unlisted or wrong):
                continue
            parts = []
            if missing:
                parts.append(f"lists {_plural(len(missing), 'file')} that "
                             f"{'is' if len(missing) == 1 else 'are'} missing")
            if unlisted:
                parts.append(f"leaves out {_plural(len(unlisted), 'file')}")
            if wrong:
                parts.append(f"has the wrong size for {_plural(len(wrong), 'file')}")
            example = (missing or unlisted or wrong)[0]
            title = f"{n}: file list (layout.json) out of date"
            detail = f"Its layout.json {', '.join(parts)} (for example {example}). "
        detail += "Rebuild writes a new one from the files that are there."
        out.append(Problem("layout", title, detail, packages=[n], paths=[pkg], fix_label="Rebuild",
                           fix=lambda pkg=pkg: rebuild_layout(pkg)))
    return out


# ---------------------------------------------------------------- liveries without their aircraft


def _aircraft_folders(pkg, strict=True):
    """Aircraft folder names (upper case) a package provides. strict: only real aircraft, not the
    folders of a livery pack."""
    airplanes = core._ci(pkg, "SimObjects", "Airplanes")
    out = set()
    try:
        names = os.listdir(airplanes) if airplanes else []
    except OSError:
        return out
    for ac in names:
        acdir = os.path.join(airplanes, ac)
        if not os.path.isdir(acdir):
            continue
        if not strict:
            out.add(ac.upper())
            continue
        cfg = core._ci(acdir, "aircraft.cfg")
        if (cfg and not core.cfg_value(core.read_text(cfg), "base_container")) or core._ci(acdir, "presets"):
            out.add(ac.upper())
    return out


def _official_aircraft(packages_dir):
    """Aircraft folder names in the sim's own downloaded packages (Store add-ons, Content Manager)."""
    out = set()
    for official in ("Official2024", "Official2020", "Official"):
        for pkg in glob.glob(os.path.join(packages_dir, official, "*", "*")):
            out |= _aircraft_folders(pkg, strict=False)
    return out


def _alnum(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _looks_stock(folder, stock_ids):
    """True if an aircraft folder name looks like one of the sim's own (streamed) aircraft."""
    f = _alnum(folder)
    if f.startswith(("asobo", "microsoft")):
        return True
    for pid in stock_ids:
        rest = _alnum(pid.split("-aircraft-", 1)[-1])
        if len(rest) >= 3 and rest in f:
            return True
    return False


def _stock_ids(community):
    from . import aircraft
    ids = set(aircraft.DEFAULT_NAMES)
    try:
        ids |= {a.package_id for a in aircraft.default_aircraft(community)}
    except OSError:
        pass
    return ids


def _airplane_dirs(pkg):
    airplanes = core._ci(pkg, "SimObjects", "Airplanes")
    try:
        return [e for e in os.scandir(airplanes) if e.is_dir()] if airplanes else []
    except OSError:
        return []


def nameless_liveries(pkg):
    """Livery folders (names) with textures but no livery.cfg: the sim doesn't list those."""
    out = []
    for ac in _airplane_dirs(pkg):
        root = core._ci(ac.path, "liveries")
        for d in glob.glob(os.path.join(glob.escape(root), "*", "*")) if root else []:
            try:
                names = [n.lower() for n in os.listdir(d)]
            except OSError:
                continue
            if "livery.cfg" not in names and any(n.startswith("texture") for n in names):
                out.append(os.path.basename(d))
    return sorted(out)


def _aircraft_parts(acdir):
    """The 3D model and systems files in an aircraft's folder: relative paths in lower case."""
    out = set()
    for d, dirs, files in os.walk(acdir):
        rel = os.path.relpath(d, acdir).replace(os.sep, "/").lower()
        if rel == ".":
            dirs[:] = [n for n in dirs if n.lower() != "liveries"]
            rel = ""
        parts = rel.split("/")
        for f in files:
            f = f.lower()
            if any(p == "model" or p.startswith("model.") for p in parts) or parts[-1] == "config" and f.endswith(".cfg"):
                out.add(f"{rel}/{f}")
    return out


def replaced_aircraft(pkg, community):
    """For a livery package that carries its own copy of an aircraft's 3D model or systems files:
    [(aircraft folder, "3D model"|"systems files"|"3D model and systems files")]. Packages without
    a livery are left alone: replacing files is what a mod for an aircraft is for."""
    own = _aircraft_folders(pkg)
    suspects = {}
    for ac in _airplane_dirs(pkg):
        if ac.name.upper() not in own and core._ci(ac.path, "liveries"):
            parts = _aircraft_parts(ac.path)
            if parts:
                suspects[ac.name.upper()] = (ac.name, parts)
    out = []
    for folder, _ in core.addon_folders(community) if suspects else []:
        for other in glob.glob(os.path.join(glob.escape(folder), "*")):
            if os.path.basename(other) == os.path.basename(pkg.rstrip("/")):
                continue
            for key in _aircraft_folders(other) & set(suspects):
                acdir = core._ci(other, "SimObjects", "Airplanes", key)
                name, parts = suspects[key]
                same = parts & _aircraft_parts(acdir)
                if same:
                    del suspects[key]
                    model = any("/config/" not in f"/{p}" for p in same)
                    systems = any("/config/" in f"/{p}" for p in same)
                    out.append((name, " and ".join(w for w, y in (("3D model", model), ("systems files", systems)) if y)))
    return out


def _check_livery_packages(folder, community):
    out = []
    for name in sorted(os.listdir(folder), key=str.lower):
        pkg = os.path.join(folder, name)
        if name.startswith(".") or not os.path.isdir(pkg):
            continue
        nameless = nameless_liveries(pkg)
        if nameless:
            out.append(Problem(
                "no-livery-cfg", f"{name}: a livery is incomplete" if len(nameless) == 1 else f"{name}: liveries are incomplete",
                f"{', '.join(nameless[:3])}{' and others' if len(nameless) > 3 else ''}: livery.cfg, the file that names "
                "a livery, is missing, so the sim probably won't list it. Look for a newer download, or tell the author.",
                packages=[name], paths=[pkg]))
        for ac, what in replaced_aircraft(pkg, community):
            out.append(Problem(
                "replaces", f"{name}: replaces parts of the aircraft",
                f"This livery brings its own {what} for the {core.pretty_aircraft(ac)}, used for every livery. Others can "
                "look wrong or invisible, and an aircraft update may not work properly. If you only fly this one, ignore this.",
                packages=[name], paths=[pkg], fix_label="Switch Off",
                fix=lambda pkg=pkg: _switch_off(pkg, community)))
    return out


class AircraftLookup:
    """Where an aircraft folder name stands: installed and on, installed but switched off, or not
    found. One place for this, shared by the Health Check and the pre-install check."""

    def __init__(self, community, extra=()):
        self.community = community
        self.on, self.off = set(), {}
        for folder, enabled in core.addon_folders(community):
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for n in names:
                pkg = os.path.join(folder, n)
                if n.startswith(".") or not os.path.isdir(pkg):
                    continue
                for ac in _aircraft_folders(pkg):
                    if enabled:
                        self.on.add(ac)
                    else:
                        self.off.setdefault(ac, pkg)
        self.known = self.on | _official_aircraft(os.path.dirname(community.rstrip("/"))) \
            | {e.upper() for e in extra}
        self._stock = None

    def status(self, aircraft, is_maddog=False):
        """'ok', 'off' (switched off), 'stock' (looks like one of the sim's own, which may be
        streamed, so we can't tell) or 'missing'."""
        ac = aircraft.upper()
        if ac in self.known or (is_maddog and core.maddog_installed(self.community)):
            return "ok"
        if ac not in self.off:
            if self._stock is None:
                self._stock = _stock_ids(self.community)
            if _looks_stock(aircraft, self._stock):
                return "stock"
            return "missing"
        return "off"


def _check_liveries(community):
    out = []
    look = AircraftLookup(community)
    off = look.off
    groups = {}
    for lv in core.scan(community):
        if lv.builtin:
            continue
        if look.status(lv.aircraft, lv.is_maddog) in ("ok", "stock"):
            continue
        groups.setdefault((lv.pkg_path, lv.aircraft.upper()), []).append(lv)
    for (pkg, ac), lvs in sorted(groups.items(), key=lambda kv: os.path.basename(kv[0][0]).lower()):
        name = os.path.basename(pkg)
        what = _plural(len(lvs), "livery", "liveries")
        label = core.pretty_aircraft(lvs[0].aircraft)
        if ac in off:
            aircraft_pkg = off[ac]
            out.append(Problem(
                "aircraft-off", f"{name}: its aircraft is switched off",
                f"{what.capitalize()} for the {label}, which is installed but switched off, so the sim "
                "doesn't show " + ("it" if len(lvs) == 1 else "them") + ". Switch On turns the aircraft back on.",
                packages=[name, os.path.basename(aircraft_pkg)], paths=[pkg, aircraft_pkg], fix_label="Switch On",
                fix=lambda a=aircraft_pkg: _switch_on(a, community)))
        else:
            out.append(Problem(
                "no-aircraft", f"{name}: aircraft not installed",
                f"{what.capitalize()} for “{label}”"
                + (f" ({lvs[0].aircraft})" if label != lvs[0].aircraft.replace("_", " ") else "") + ", which isn't in Community or "
                "Community2024, nor one of the sim's own aircraft. Install the aircraft to fly "
                + ("it" if len(lvs) == 1 else "them") + ". If you installed it in another way, ignore this.",
                packages=[name], paths=[pkg]))
    return out


def _switch_off(pkg_path, community):
    return _switch(pkg_path, False, community, "that livery isn't there any more")


def _switch_on(pkg_path, community):
    return _switch(pkg_path, True, community, "that aircraft isn't there any more")


def _switch(pkg_path, on, community, gone):
    pkg = next((p for p in core.scan_packages(community) if p.path == pkg_path), None)
    if pkg is None:
        raise core.InstallError(gone)
    new = core.set_enabled(pkg, on, community)

    def undo():
        back = next((p for p in core.scan_packages(community) if p.path == new), None)
        if back is not None:
            core.set_enabled(back, not on, community)
    return undo


# ---------------------------------------------------------------- the app's own leftovers


def _leftovers(community, keep=()):
    """Old install work folders and held removals nothing can undo any more."""
    packages_dir = os.path.dirname(community.rstrip("/"))
    keep = {os.path.normpath(k) for k in keep}
    items = []
    now = time.time()
    for p in glob.glob(os.path.join(packages_dir, ".mlm-work", "*")):
        try:
            if now - os.path.getmtime(p) > WORK_GRACE:
                items.append(p)
        except OSError:
            pass
    for slot in glob.glob(os.path.join(core.held_dir(community), "r-*")):
        try:
            inside = [os.path.join(slot, i) for i in os.listdir(slot)]
        except OSError:
            continue
        if not any(os.path.normpath(i) in keep for i in inside):
            items.append(slot)
    return items


def clean_up(items):
    """Send leftovers to the desktop trash (no undo here; they can be restored from the trash)."""
    for p in items:
        if not os.path.exists(p):
            continue
        if os.path.basename(p).startswith("r-"):       # a holding slot: trash what's in it
            for i in os.listdir(p):
                core.trash(os.path.join(p, i))
            try:
                os.rmdir(p)
            except OSError:
                pass
        else:
            core.trash(p)
    return None


def _check_leftovers(community, keep):
    items = _leftovers(community, keep)
    if not items:
        return []
    size = sum(core.tree_size(p) for p in items)
    return [Problem(
        "leftovers", "Leftover work files from this app",
        f"{_plural(len(items), 'folder')} ({core.human_size(size)}) left in Packages/.mlm-work or "
        "Packages/.mlm-removed, e.g. after the app was closed during an install. "
        "Clean Up moves them to the trash.",
        packages=[os.path.basename(p) for p in items], paths=items, fix_label="Clean Up",
        fix=lambda items=items: clean_up(items))]


# ---------------------------------------------------------------- all checks


def check(community=None, keep=()):
    """Every problem found, most serious first. keep: held paths of removals that can still be
    undone (the app's pending removals), so they aren't reported as leftovers."""
    community = community or core.community_path()
    if not community or not os.path.isdir(community):
        return []
    folders = [community]
    c24 = core.community2024_path(community)
    if os.path.isdir(c24):
        folders.append(c24)
    out = []
    for f in folders:
        out += _check_folders(f, community)
    for f in folders:
        out += _check_layout(f)
    for f in folders:
        out += _check_livery_packages(f, community)
    out += _check_liveries(community)
    out += _check_leftovers(community, keep)
    return out
