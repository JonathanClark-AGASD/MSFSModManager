"""Back up and restore the app's own data and the sim files it changes, as one file.

The file is a zip (its own extension, so it is never taken for an add-on download):
  manifest.json           format, app version, date, installed add-ons, which pictures are in use
  settings.json           preferences, add-on profiles, Linux side programs
  sim/exe.xml, sim/maddogx.ini
  backups/…               the app's safety copies of those two
  controls/*.json         notes about control layouts, saved controller check-ups, names for axes and buttons,
                          throttle stops
  names/*.json            renames: the original and the new name
  pictures/…              kept original pictures and the user's own images
  applied/<key>/<path>    the pictures now in use, by their path in the add-on's package
  converted/…             the 2020 versions of converted liveries (can be left out)
Add-ons themselves are never in it.

A backup is treated as untrusted. open_backup() checks every name, size and value before
anything is offered; restore() unpacks to a staging folder, checks again, and only then changes
files, one by one through a Journal that can put every one of them back. The journal of the last
restore is kept, so it can be undone later too.
"""
import hashlib
import json
import contextlib
import os
import re
import shutil
import stat
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field

from . import __version__, companions, controllers, controls, convert, core, history, names, throttles

FORMAT = 2                 # 2 adds controls/; a backup without it is still written as 1
EXT = ".msfsbackup"
PARTS = {
    "settings": "Settings and add-on profiles",
    "linux": "Linux side programs",
    "exe": "Programs MSFS starts (exe.xml)",
    "maddog": "Maddog X settings",
    "controls": "Control notes, check-ups and throttle stops",
    "names": "Renamed add-ons and liveries",
    "pictures": "Chosen pictures",
    "converted": "Originals of converted liveries",
}
SAFETY_COPIES = {"exe.xml.original": "exe", "exe.xml.previous": "exe", "maddogx.ini.original": "maddog"}
IMAGE_EXT = (".png", ".jpg", ".jpeg")
MAX_FILES = 300_000
MAX_SMALL = 4 << 20        # settings, exe.xml, a rename…
MAX_MANIFEST = 32 << 20
MAX_IMAGE = 256 << 20
SPARE = 20 << 20           # free space to leave
CHUNK = 1 << 20


class BackupError(core.InstallError):
    pass


class Incomplete(BackupError):
    """A restore failed and not everything could be put back yet: it can still be undone."""


class Cancelled(BackupError):
    pass


# ---------------------------------------------------------------- names in the file

def _safe(name):
    """A plain relative path: no root, no '..', no backslashes, drive letters or control characters."""
    return bool(name) and len(name) < 2000 and not re.search(r"[\\\x00-\x1f\x7f]", name) \
        and not re.match(r"^[A-Za-z]:", name) and all(p not in ("", ".", "..") for p in name.split("/"))


def _simple(name):
    return isinstance(name, str) and _safe(name) and "/" not in name


_KEY = r"[a-z0-9-]+/(?:_aircraft|[a-z0-9-]+)"
_IMG = r"[^/]+\.(?:png|jpe?g)"
_PATTERNS = [(re.compile(p + r"\Z", re.I if "png" in p else 0), part, limit) for p, part, limit in (
    (r"manifest\.json", "manifest", MAX_MANIFEST),
    (r"settings\.json", "settings", MAX_SMALL),
    (r"sim/exe\.xml", "exe", MAX_SMALL),
    (r"sim/maddogx\.ini", "maddog", MAX_SMALL),
    (r"controls/(?:notes|checkups|axes|throttles)\.json", "controls", MAX_SMALL),
    (r"names/[a-z0-9-]+\.json", "names", MAX_SMALL),
    (rf"pictures/{_KEY}/original/\.(?:existed|targets)", "pictures", MAX_SMALL),
    (rf"pictures/{_KEY}/original/(?:.+/)?{_IMG}", "pictures", MAX_IMAGE),
    (rf"pictures/{_KEY}/mine/{_IMG}", "pictures", MAX_IMAGE),
    (rf"pictures/[a-z0-9-]+/_download/{_IMG}", "pictures", MAX_IMAGE),
    (rf"applied/{_KEY}/(?:.+/)?{_IMG}", "pictures", MAX_IMAGE),
    (r"converted/[^/]+/record\.json", "converted", MAX_SMALL),
    (r"converted/[^/]+/original/[^/]+/.+", "converted", None))]


def _kind(name):
    """(part, size limit) for a name that belongs in a backup, else None."""
    if not _safe(name):
        return None
    if name.startswith("backups/"):
        part = SAFETY_COPIES.get(name[8:])
        return part and (part, MAX_SMALL)
    if name.startswith("converted/") and os.path.splitext(name)[1].lower() in core.FORBIDDEN_EXT:
        return None                       # no programs, as everywhere in the app
    return next(((part, limit) for rx, part, limit in _PATTERNS if rx.match(name)), None)


# ---------------------------------------------------------------- checking contents

def _text(v, limit=500):
    return v if isinstance(v, str) and len(v) <= limit and not re.search(r"[\x00-\x1f\x7f]", v) else ""


def _clean_linux(got):
    out = []
    for e in got if isinstance(got, list) else []:
        path = _text(e.get("path"), 4096) if isinstance(e, dict) else ""
        if path.startswith("/") and not any(p["path"] == path for p in out):
            p = {"name": _text(e.get("name")) or os.path.basename(path), "path": path}
            if e.get("with_msfs") is True:
                p["with_msfs"] = True
            out.append(p)
    return out


def _clean_settings(s):
    """Only the settings this version knows, with the types it expects."""
    s = s if isinstance(s, dict) else {}
    out = {}
    if s.get("picture_size") in ("small", "medium", "large"):
        out["picture_size"] = s["picture_size"]
    if s.get("keep_previous") is True:
        out["keep_previous"] = True
    path = _text(s.get("community_path"), 4096)
    if path.startswith("/"):
        out["community_path"] = path
    profiles = {}
    for name, p in (s.get("profiles") if isinstance(s.get("profiles"), dict) else {}).items():
        if _text(name) and isinstance(p, dict):
            profiles[name] = {k: [n for n in (p.get(k) if isinstance(p.get(k), list) else []) if _simple(n)]
                              for k in ("enabled", "disabled")}
    if profiles:
        out["profiles"] = profiles
    sort = s.get("sort") if isinstance(s.get("sort"), dict) else {}
    sort = {k: v for k, v in sort.items() if k in ("aircraft", "all", "addons") and v in ("name", "size", "date")}
    if sort:
        out["sort"] = sort
    installed = s.get("installed") if isinstance(s.get("installed"), dict) else {}
    installed = {n: t for n, t in installed.items()
                 if _simple(n) and type(t) in (int, float) and 0 < t < 1e11}
    if installed:
        out["installed"] = installed
    linux = _clean_linux(s.get("linux_programs"))
    if linux:
        out["linux_programs"] = linux
    return out


@dataclass
class Program:
    name: str
    path: str
    args: str = ""
    starts: bool = False     # starts together with MSFS
    found: bool = True       # its file is on this computer
    linux: bool = False


def exe_programs(data, community=None):
    """The programs an exe.xml makes MSFS start. Every element with a <Path> counts, whatever it
    is called, so nothing that could run stays unlisted."""
    if b"\0" in data or re.search(rb"<!(DOCTYPE|ENTITY)", data, re.I):
        raise BackupError("the exe.xml in it isn't a normal one")
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        raise BackupError("the exe.xml in it isn't valid XML")
    out = []
    for el in root.iter():
        kids = {str(c.tag).lower(): " ".join("".join(c.itertext()).split()) for c in el}
        if kids.get("path"):
            out.append(Program(kids.get("name") or "(no name)", kids["path"], kids.get("commandline", ""),
                               kids.get("disabled", "").lower() != "true",
                               companions.to_linux(kids["path"], community) is not None))
    return out


NAME_FILES = {"manifest.json": (None, "title"), "livery.cfg": ("GENERAL", "name"),
              "aircraft.cfg": ("FLTSIM.0", "ui_variation")}


def _clean_name(r):
    """A rename record with checked values, or None."""
    if not isinstance(r, dict) or not _simple(r.get("package")) or not _safe(str(r.get("file") or "")):
        return None
    base = os.path.basename(r["file"]).lower()
    if base not in NAME_FILES or (base == "manifest.json" and r["file"] != "manifest.json"):
        return None
    new, original = names.clean(_text(r.get("renamed_to"))), _text(r.get("original"))
    if not new or not original or (base != "manifest.json" and '"' in original):
        return None
    return {"package": r["package"], "file": r["file"], "key": NAME_FILES[base][1], "original": original,
            "had_key": r.get("had_key") is not False, "renamed_to": new}


def _subject(root, rec):
    section, key = NAME_FILES[os.path.basename(rec["file"]).lower()]
    s = names.Subject(root, rec["package"], rec["file"], section, key, None,
                      "add-on" if section is None else "livery")
    if os.path.isfile(s.path):
        s.current = names._get(s)
    return s


def _clean_record(r, package):
    if not isinstance(r, dict) or r.get("package") != package or not _simple(r.get("original")):
        return None
    out = {"package": package, "original": r["original"], "aircraft": _text(r.get("aircraft")),
           "converted": _text(r.get("converted")), "moved_from_community": r.get("moved_from_community") is True}
    if r.get("folder") == core.COMMUNITY2024:
        out["folder"] = core.COMMUNITY2024
    return out


def _is_image(path):
    with open(path, "rb") as fh:
        head = fh.read(8)
    return head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")


# ---------------------------------------------------------------- pictures in packages

def _digest(path):
    h = hashlib.sha1()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _installed(community):
    """{package folder name: path}; a switched-on copy wins over a switched-off one."""
    out = {}
    for folder, _ in core.addon_folders(community):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if not name.startswith(".") and os.path.isdir(os.path.join(folder, name)):
                out.setdefault(name, os.path.join(folder, name))
    return out


def _picture_root(pkg, key):
    """The folder in a package that a picture key (pictures._key) stands for, or None."""
    want = key.split("/")[1]
    if want == "_aircraft":
        return "."
    second = None
    for d, dirs, _ in os.walk(pkg):
        rel = os.path.relpath(d, pkg)
        if rel != ".":
            if core.slug(rel) == want:
                return rel
            if core.slug(os.path.basename(rel)) == want:
                second = second or rel
        if rel.count(os.sep) >= 7:
            dirs[:] = []
    return second


def _kept_targets(orig, pkg, root):
    """The package files a picture change wrote, from the kept originals."""
    rels = [r for r in core.read_text(os.path.join(orig, ".targets")).splitlines() if r]
    if rels:
        return rels
    existed = set(core.read_text(os.path.join(orig, ".existed")).splitlines())
    out = []                            # originals from before paths were recorded: only file names
    for d, _, files in os.walk(os.path.join(pkg, root)):
        for f in files:
            if f.lower().startswith("thumbnail") and f.lower().endswith(IMAGE_EXT) and \
                    (f in existed or os.path.basename(d).lower() == "thumbnail"):
                out.append(os.path.relpath(os.path.join(d, f), pkg).replace(os.sep, "/"))
    return out


def _kept_original(orig, rel):
    """The kept original file for a target, or None when the picture change added that file."""
    for p in (os.path.join(orig, "files", rel), os.path.join(orig, os.path.basename(rel))):
        if os.path.isfile(p):
            return p
    return None


def _in_use(community):
    """{picture key: (package name, package path, [target])} for the pictures now in use."""
    home = os.path.join(core.DATA_HOME, "pictures")
    by_slug = {}
    for name, path in _installed(community).items():
        by_slug.setdefault(core.slug(name) or "pkg", []).append((name, path))
    out = {}
    for slug in sorted(os.listdir(home)) if os.path.isdir(home) else []:
        for sub in sorted(os.listdir(os.path.join(home, slug))) if os.path.isdir(os.path.join(home, slug)) else []:
            orig = os.path.join(home, slug, sub, "original")
            if not os.path.isdir(orig):
                continue
            key = f"{slug}/{sub}"
            for name, path in by_slug.get(slug, []):
                root = _picture_root(path, key)
                if root is None:
                    continue
                rels = [r for r in _kept_targets(orig, path, root)
                        if os.path.isfile(os.path.join(path, r)) and _kind(f"applied/{key}/{r}")]
                # an update may have brought the author's own picture back: nothing to keep then
                if any(_digest(os.path.join(path, r)) != _digest(_kept_original(orig, r) or "") for r in rels):
                    out[key] = (name, path, rels)
                    break
    return out


# ---------------------------------------------------------------- backing up

def default_name(now=None):
    return f"MSFS 24 Mod Manager {time.strftime('%Y-%m-%d', time.localtime(now))}{EXT}"


def _tree(top, prefix, out, skipped):
    """Add the regular files under `top` that belong in a backup. Links are never followed."""
    for d, dirs, files in os.walk(top):
        dirs.sort()
        for f in sorted(files) + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            full = os.path.join(d, f)
            name = prefix + "/" + os.path.relpath(full, top).replace(os.sep, "/")
            kind = _kind(name)
            try:
                name.encode()
                st = os.lstat(full)
            except (OSError, UnicodeEncodeError):
                kind = None
                st = None
            if not kind or not stat.S_ISREG(st.st_mode) or (kind[1] and st.st_size > kind[1]):
                skipped.append(name.encode("utf-8", "replace").decode())
                continue
            out.append((name, full, st.st_size))


def _small(path):
    """The bytes of a small sim or app file, or None."""
    try:
        if os.path.getsize(path) <= MAX_SMALL:
            with open(path, "rb") as fh:
                return fh.read()
    except (OSError, TypeError):
        pass
    return None


def maddog_ini(community=None):
    pkg = core.find_package(core.MADDOG_PKG, community)
    path = pkg and os.path.join(pkg, "Data", "maddogx.ini")
    return path if path and os.path.isfile(path) else None


def _collect(community, include_converted):
    """What goes in: ([(name, bytes or None, path, size)], {picture key: …}, [skipped])."""
    data, files, skipped = [], [], []
    s = _clean_settings(core.load_settings())
    past = history.entries()
    if past:        # inside settings.json: versions that don't know it can still read the backup
        s["history"] = past
    if s:
        data.append(("settings.json", json.dumps(s, indent=2, ensure_ascii=False).encode()))
    exe = _small(companions.exe_xml(community))
    if exe is not None:
        try:
            exe_programs(exe, community)
            data.append(("sim/exe.xml", exe))
        except BackupError:
            skipped.append("exe.xml (the sim's file isn't valid XML)")
    ini = _small(maddog_ini(community))
    if ini is not None:
        data.append(("sim/maddogx.ini", ini))
    for name in sorted(SAFETY_COPIES):
        raw = _small(os.path.join(core.DATA_HOME, "backups", name))
        if raw is not None:
            data.append((f"backups/{name}", raw))
    notes, checks = controls.load_notes(), controllers.results()
    if notes:
        data.append(("controls/notes.json", json.dumps({"notes": notes}, indent=2).encode()))
    if checks:
        data.append(("controls/checkups.json", json.dumps({"results": checks[::-1]}, indent=1).encode()))
    axes = controllers.all_axis_names()
    if axes:
        data.append(("controls/axes.json", json.dumps({"names": axes}, indent=2).encode()))
    stops = throttles.for_backup()
    if stops:
        data.append(("controls/throttles.json", json.dumps({"saved": stops}, indent=1).encode()))
    home = names._home()
    for f in sorted(os.listdir(home)) if os.path.isdir(home) else []:
        rec = _clean_name(core.read_json(os.path.join(home, f)))
        if not rec or not _kind(f"names/{f}"):
            continue
        root = core.find_package(rec["package"], community)
        if root and _subject(root, rec).current != rec["renamed_to"]:
            continue                      # the add-on was updated and has its own name again
        data.append((f"names/{f}", json.dumps(rec, indent=2).encode()))
    _tree(os.path.join(core.DATA_HOME, "pictures"), "pictures", files, skipped)
    used = _in_use(community)
    for key, (_, path, rels) in used.items():
        for r in rels:
            full = os.path.join(path, r)
            files.append((f"applied/{key}/{r}", full, os.path.getsize(full)))
    if include_converted:
        for package, rec in sorted(convert.records().items()):
            top = os.path.join(convert.keep_home(), package)
            rec = _clean_record(rec, package) if _simple(package) else None
            if rec and os.path.isdir(os.path.join(top, "original", rec["original"])):
                data.append((f"converted/{package}/record.json", json.dumps(rec, indent=2).encode()))
                _tree(os.path.join(top, "original", rec["original"]),
                      f"converted/{package}/original/{rec['original']}", files, skipped)
    return ([(n, raw, None, len(raw)) for n, raw in data] + [(n, None, p, size) for n, p, size in files],
            used, skipped)


def sizes(community=None):
    """(bytes without converted originals, bytes of converted originals, how many of those)."""
    community = community or core.community_path()
    entries, _, _ = _collect(community, True)
    conv = [e for e in entries if e[0].startswith("converted/")]
    return (sum(e[3] for e in entries) - sum(e[3] for e in conv), sum(e[3] for e in conv),
            sum(e[0].endswith("/record.json") and e[0].count("/") == 2 for e in conv))


@dataclass
class Saved:
    path: str
    size: int
    skipped: list


def _need_space(folder, needed, what):
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    if needed + SPARE > free:
        raise BackupError(f"not enough free space for {what}: it needs {core.human_size(needed)}, "
                          f"and {core.human_size(free)} is free on that drive")


def create(dest, include_converted=True, community=None, progress=None, cancelled=None):
    """Write a backup to `dest`. It appears there only when it is complete and has been checked."""
    community = community or core.community_path()
    entries, used, skipped = _collect(community, include_converted)
    addons = [{"name": p.name, "title": p.title, "version": p.version, "enabled": p.enabled,
               "folder": core.COMMUNITY2024 if p.only2024 else "Community"}
              for p in core.scan_packages(community)] if community else []
    manifest = {"format": FORMAT if any(e[0].startswith("controls/") for e in entries) else 1, "app": "MSFS 24 Mod Manager", "app_version": __version__,
                "created": time.strftime("%Y-%m-%d %H:%M"), "converted_included": bool(include_converted),
                "addons": addons,
                "pictures": {k: {"package": name, "targets": rels} for k, (name, _, rels) in used.items()}}
    raw = json.dumps(manifest, indent=1).encode()
    entries.insert(0, ("manifest.json", raw, None, len(raw)))
    total = sum(e[3] for e in entries)
    folder = os.path.dirname(os.path.abspath(dest))
    _need_space(folder, total + 300 * len(entries), "the backup")
    tmp = os.path.join(folder, f".{os.path.basename(dest)}.{os.getpid()}.part")
    done = 0
    try:
        with zipfile.ZipFile(tmp, "w") as z:
            for name, data, path, size in entries:
                when = time.localtime(max(315619200, os.path.getmtime(path) if path else time.time()))
                info = zipfile.ZipInfo(name, when[:6])
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                info.compress_type = zipfile.ZIP_STORED if name.lower().endswith(IMAGE_EXT) else zipfile.ZIP_DEFLATED
                info.file_size = size           # lets zipfile pick the large-file format when needed
                info._compresslevel = 1
                with z.open(info, "w") as out:
                    if data is not None:
                        out.write(data)
                        done += size
                    else:
                        with open(path, "rb") as fh:
                            for chunk in iter(lambda: fh.read(CHUNK), b""):
                                if cancelled and cancelled():
                                    raise Cancelled("the backup was cancelled")
                                out.write(chunk)
                                done += len(chunk)
                                if progress:
                                    progress(min(1.0, done / (total or 1)))
        if cancelled and cancelled():
            raise Cancelled("the backup was cancelled")
        with open_backup(tmp, community):       # a backup this version can't read back is no use
            pass
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return Saved(dest, os.path.getsize(dest), skipped)


# ---------------------------------------------------------------- opening a backup

@dataclass
class Backup:
    """An opened, checked backup. Close it when done (or use it in a `with`)."""
    path: str
    zip: zipfile.ZipFile
    manifest: dict
    settings: dict
    names: list
    exe: bytes
    programs: list                      # every side program in it, Windows and Linux
    counts: dict = field(default_factory=dict)       # {part: number of things}
    bytes: dict = field(default_factory=dict)        # {part: unpacked size}
    missing: list = field(default_factory=list)      # add-ons in it that aren't installed here
    notes: list = field(default_factory=list)        # about control layouts
    checkups: list = field(default_factory=list)     # saved controller check-ups, oldest first
    axes: dict = field(default_factory=dict)         # {controller: {axis or button: name}}
    stops: list = field(default_factory=list)        # saved throttle stops, newest first
    history: list = field(default_factory=list)      # what changed among the add-ons, oldest first

    @property
    def parts(self):
        return [p for p in PARTS if self.counts.get(p)]

    def close(self):
        self.zip.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _read_small(z, name):
    with z.open(name) as fh:
        return fh.read()


def _json(z, name):
    try:
        return json.loads(_read_small(z, name).decode("utf-8"))
    except (ValueError, RecursionError):
        raise BackupError(f"{name} in it is damaged")


def open_backup(path, community=None):
    """Check a backup and say what is in it, without changing anything."""
    community = community or core.community_path()
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        raise BackupError("this isn't a backup made by MSFS 24 Mod Manager")
    try:
        return _check(path, z, community)
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError, zipfile.zlib.error) as e:
        z.close()
        raise BackupError(f"the backup is damaged ({e})")
    except BaseException:
        z.close()
        raise


def _check(path, z, community):
    infos = z.infolist()
    if len(infos) > MAX_FILES:
        raise BackupError("the backup holds too many files")
    names_in = [i.filename for i in infos]
    if "manifest.json" not in names_in:
        raise BackupError("this isn't a backup made by MSFS 24 Mod Manager")
    if len(set(names_in)) != len(names_in):
        raise BackupError("the backup holds the same file twice")
    if z.getinfo("manifest.json").file_size > MAX_MANIFEST:
        raise BackupError("the backup's list of contents is too large")
    m = _json(z, "manifest.json")
    if not isinstance(m, dict) or type(m.get("format")) is not int or m["format"] < 1:
        raise BackupError("this isn't a backup made by MSFS 24 Mod Manager")
    if m["format"] > FORMAT:
        raise BackupError("this backup was made by a newer version of the app. Update the app, then restore it")
    size = {}
    for i in infos:
        kind = _kind(i.filename) if i.orig_filename == i.filename else None
        mode = i.external_attr >> 16
        if not kind or (stat.S_IFMT(mode) and not stat.S_ISREG(mode)):
            raise BackupError(f"the backup holds something that doesn't belong in one: {ascii(i.filename)[:120]}")
        if i.flag_bits & 1 or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BackupError("the backup is packed in a way the app doesn't use")
        if kind[1] and i.file_size > kind[1]:
            raise BackupError(f"a file in the backup is too large: {i.filename[:120]}")
        size[kind[0]] = size.get(kind[0], 0) + i.file_size
    have = set(names_in)
    m = {"format": m["format"], "app_version": _text(m.get("app_version")), "created": _text(m.get("created")),
         "converted_included": m.get("converted_included") is not False,
         "addons": _clean_addons(m.get("addons")), "pictures": _clean_pictures(m.get("pictures"), have)}

    b = Backup(path, z, m, {}, [], b"", [])
    b.bytes = size
    if "settings.json" in have:
        raw = _json(z, "settings.json")
        b.settings = _clean_settings(raw)
        b.history = history.clean(raw.get("history") if isinstance(raw, dict) else None)
    if "sim/exe.xml" in have:
        b.exe = _read_small(z, "sim/exe.xml")
        b.programs = exe_programs(b.exe, community)
    b.programs += [Program(e["name"], e["path"], "", e.get("with_msfs", False),
                           companions._host_test("-f", e["path"]), True)
                   for e in b.settings.get("linux_programs", [])]
    if "controls/notes.json" in have:
        b.notes = controls.clean_notes(_json(z, "controls/notes.json"))
    if "controls/checkups.json" in have:
        b.checkups = controllers.clean_results(_json(z, "controls/checkups.json"))
    if "controls/axes.json" in have:
        b.axes = controllers.clean_axis_names(_json(z, "controls/axes.json"))
    if "controls/throttles.json" in have:
        b.stops = throttles.clean_saved(_json(z, "controls/throttles.json"))
    for n in sorted(have):
        if n.startswith("names/"):
            rec = _clean_name(_json(z, n))
            if rec:
                b.names.append(rec)
    for n in have:
        if n.startswith("converted/"):
            _, package, rest = n.split("/", 2)
            rec = _clean_record(_json(z, n), package) if rest == "record.json" else None
            if rest == "record.json" and not rec:
                raise BackupError(f"the note for a converted livery is damaged: {package[:120]}")
            if rest != "record.json" and f"converted/{package}/record.json" not in have:
                raise BackupError(f"the note for a converted livery is missing: {package[:120]}")
    b.counts = {"settings": sum(len(v) if k == "profiles" else 1 for k, v in b.settings.items()
                                if k != "linux_programs") + int(bool(b.history)),
                "linux": len(b.settings.get("linux_programs", [])),
                "exe": int(bool(b.exe)), "maddog": int("sim/maddogx.ini" in have), "names": len(b.names),
                "controls": len(b.notes) + len(b.checkups) + sum(map(len, b.axes.values())) + len(b.stops),
                "pictures": len(m["pictures"]) or sum(n.startswith("pictures/") for n in have),
                "converted": sum(n.startswith("converted/") and n.count("/") == 2 for n in have)}
    installed = _installed(community)
    b.missing = [a for a in m["addons"] if a["name"] not in installed]
    return b


def _clean_addons(got):
    out = []
    for a in got if isinstance(got, list) else []:
        if isinstance(a, dict) and _simple(a.get("name")):
            out.append({"name": a["name"], "title": _text(a.get("title")) or a["name"],
                        "version": _text(a.get("version")), "enabled": a.get("enabled") is True,
                        "folder": core.COMMUNITY2024 if a.get("folder") == core.COMMUNITY2024 else "Community"})
    return out


def _clean_pictures(got, have):
    out = {}
    for key, p in (got if isinstance(got, dict) else {}).items():
        if not isinstance(p, dict) or not _simple(p.get("package")) or not isinstance(p.get("targets"), list):
            continue
        rels = [r for r in p["targets"] if isinstance(r, str) and f"applied/{key}/{r}" in have]
        if rels and key.split("/")[0] == (core.slug(p["package"]) or "pkg"):
            out[key] = {"package": p["package"], "targets": rels}
    return out


# ---------------------------------------------------------------- undo

class Journal:
    """Copies of files as they were before a restore changed them, so that it can be undone.

    Entries that belong together (a picture's files and its kept originals) share a group: when
    one of them was changed again later, by the user or an add-on update, a later undo leaves the
    whole group alone, so nothing newer is overwritten."""

    def __init__(self, folder):
        self.folder, self.entries, self.meta, self.after = folder, {}, {}, None
        self.file = os.path.join(folder, "journal.jsonl")

    @classmethod
    def start(cls, folder, meta):
        j = cls(folder)
        shutil.rmtree(folder, ignore_errors=True)
        try:
            os.makedirs(folder)
            j.meta = meta
            j._line({"meta": meta})
        except BaseException:       # nothing was changed yet: leave no "interrupted restore" behind
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return j

    @classmethod
    def load(cls, folder):
        j = cls(folder)
        try:
            with open(j.file, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
        except OSError:
            return None
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                break                       # the app stopped while writing this line: nothing followed
            if "meta" in e:
                j.meta = e["meta"]
            elif "after" in e:
                j.after = e["after"]
            else:
                j.entries[e["path"]] = e
        return j

    def _line(self, obj):
        with open(self.file, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj) + "\n")

    def track(self, path, pkg=None, group=None, tree=False):
        """Call before `path` is changed, made or removed. tree: a whole folder about to be made."""
        e = self.entries.get(path)
        if e:
            if group and group not in e["groups"]:
                e["groups"].append(group)
                self._line(e)
            return
        made, d = [], os.path.dirname(path)
        while d and not os.path.isdir(d):
            made.append(d)
            d = os.path.dirname(d)
        e = {"path": path, "copy": None, "pkg": pkg, "groups": [group] if group else [], "tree": tree, "made": made}
        if os.path.isfile(path):
            e["copy"] = str(len(self.entries))
            shutil.copy2(path, os.path.join(self.folder, e["copy"]))
        self._line(e)
        self.entries[path] = e

    def before(self, path):
        """The file as it was before the restore, or None if there was none."""
        e = self.entries.get(path)
        if e is None:
            return path if os.path.isfile(path) else None
        return os.path.join(self.folder, e["copy"]) if e["copy"] else None

    @staticmethod
    def _state(e, path=None):
        path = path or e["path"]
        return _digest(os.path.join(path, "record.json") if e["tree"] else path)

    def finish(self):
        self.after = {p: self._state(e) for p, e in self.entries.items()}
        self._line({"after": self.after})

    def _where(self, e, community):
        """Where the file is now: its add-on may have been switched on or off since."""
        if not e["pkg"]:
            return e["path"]
        name, root = e["pkg"]
        now = root if os.path.isdir(root) else core.find_package(name, community)
        return os.path.join(now, os.path.relpath(e["path"], root)) if now else None

    def undo(self, community=None):
        """Put everything back. Returns the add-ons left alone because they changed since."""
        where = {p: self._where(e, community) for p, e in self.entries.items()}
        skip, changed = set(), set()
        if self.after is not None:
            for p, e in self.entries.items():
                if not e["pkg"] and not e["groups"] and not e["tree"]:
                    continue                # settings and program lists always go back
                if os.path.basename(p) == "layout.json" and e["pkg"]:
                    continue
                now = where[p] and self._state(e, where[p])
                old = _digest(os.path.join(self.folder, e["copy"])) if e["copy"] else None
                if where[p] is None or now not in (self.after.get(p), old):
                    changed.add(p)
                    skip.update(e["groups"])
        errors, touched, left = [], {}, set()
        # new files go first: removing them frees room for putting the old ones back
        order = sorted(reversed(list(self.entries.items())), key=lambda pe: bool(pe[1]["copy"]))
        for p, e in order:
            if p in changed or skip & set(e["groups"]):
                left.add(e["pkg"][0] if e["pkg"] else os.path.basename(p))
                continue
            path = where[p]
            layout = bool(e["pkg"]) and os.path.basename(p) == "layout.json"
            if path is None or (layout and self.after is not None and self._state(e, path) != self.after.get(p)):
                continue                    # its entries are brought up to date below
            try:
                if e["tree"]:
                    shutil.rmtree(path, ignore_errors=True)
                elif e["copy"]:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    _copy(os.path.join(self.folder, e["copy"]), path, shutil.copy2)
                elif os.path.lexists(path):
                    os.remove(path)
                for d in e["made"]:
                    try:
                        os.rmdir(d)
                    except OSError:
                        break
                if e["pkg"] and not layout:
                    rel = os.path.relpath(p, e["pkg"][1])
                    touched.setdefault(path[:-len(rel) - 1], []).append(rel.replace(os.sep, "/"))
            except OSError as err:
                errors.append(f"{path}: {err}")
        if self.after is not None:
            for root, rels in touched.items():
                e = next((e for p, e in self.entries.items() if where[p] == os.path.join(root, "layout.json")), None)
                same = e and e["copy"] and _digest(os.path.join(root, "layout.json")) == \
                    _digest(os.path.join(self.folder, e["copy"]))
                rels = [r for r in rels if r != "manifest.json"]    # not listed in layout.json
                if rels and not same and os.path.isfile(os.path.join(root, "layout.json")):
                    try:
                        core.update_layout_files(root, rels)
                    except OSError as err:
                        errors.append(f"{root}: {err}")
        if errors:
            raise BackupError("some files couldn't be put back:\n" + "\n".join(errors[:8]))
        shutil.rmtree(self.folder, ignore_errors=True)
        return sorted(left, key=str.lower)


def _undo_dir():
    return os.path.join(core.DATA_HOME, "last-restore")


def last_restore():
    """(date of the restore, date of its backup, True if it was interrupted) or None."""
    for folder, broken in ((_undo_dir() + ".new", True), (_undo_dir(), False)):
        j = Journal.load(folder)
        if j and (broken or j.after is not None):
            return j.meta.get("restored", ""), j.meta.get("created", ""), broken
    return None


def undo_last(community=None):
    """Undo the last restore (or one that was interrupted). Returns what was left alone."""
    if core.sim_running():
        raise BackupError("close MSFS first")
    j = Journal.load(_undo_dir() + ".new") or Journal.load(_undo_dir())
    if not j:
        raise BackupError("there's no restore to undo")
    left = j.undo(community or core.community_path())
    core.community_path(refresh=True)
    return left


# ---------------------------------------------------------------- restoring

@dataclass
class Summary:
    done: list = field(default_factory=list)        # what was restored, one line each
    notes: list = field(default_factory=list)       # what was left out and why
    missing: list = field(default_factory=list)     # add-ons in the backup that aren't installed


def _stop(cancelled):
    if cancelled and cancelled():
        raise Cancelled("the restore was cancelled")


def _staging():
    return os.path.join(core.DATA_HOME, "restore-staging")


def clean_staging():
    """Drop what an interrupted restore unpacked (it can be gigabytes). Never the undo journal."""
    shutil.rmtree(_staging(), ignore_errors=True)


def _unpack(b, wanted, folder, progress, cancelled=None):
    """Unpack the chosen parts into the staging folder. Reading a file to its end also checks it."""
    todo = [i for i in b.zip.infolist() if _kind(i.filename)[0] in wanted]
    total = sum(i.file_size for i in todo)
    _need_space(folder, total, "restoring")
    done = 0
    for i in todo:
        dst = os.path.join(folder, *i.filename.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with b.zip.open(i) as src, open(dst, "xb") as out:
            for chunk in iter(lambda: src.read(CHUNK), b""):
                _stop(cancelled)
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress(min(1.0, done / (total or 1)))
        if i.filename.startswith("converted/"):
            try:
                t = time.mktime(tuple(i.date_time) + (0, 0, -1))
                os.utime(dst, (t, t))
            except (OverflowError, ValueError, OSError):
                pass
        if i.filename.lower().endswith(IMAGE_EXT) and _kind(i.filename)[0] == "pictures" and not _is_image(dst):
            raise BackupError(f"a picture in the backup isn't an image: {i.filename[:120]}")


def restore(b, parts, community=None, progress=None, cancelled=None):
    """Restore the chosen parts of an opened backup. If anything goes wrong, every file is put
    back as it was and the error is raised. cancelled() returning True stops it the same way."""
    parts = [p for p in b.parts if p in parts]
    if not parts:
        raise BackupError("choose at least one part to restore")
    if core.sim_running():
        raise BackupError("close MSFS first")
    if Journal.load(_undo_dir() + ".new"):
        raise BackupError("an earlier restore was interrupted. Undo it first")
    community = community or core.community_path()
    os.makedirs(core.DATA_HOME, exist_ok=True)
    stage = _staging()
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    j = None
    try:
        try:
            _unpack(b, parts, stage, progress, cancelled)
        except (zipfile.BadZipFile, EOFError, RuntimeError, NotImplementedError, zipfile.zlib.error) as e:
            raise BackupError(f"the backup is damaged ({e}). Nothing was changed")
        if core.sim_running():                  # unpacking can take a while
            raise BackupError("close MSFS first")
        j = Journal.start(_undo_dir() + ".new", {"restored": time.strftime("%Y-%m-%d %H:%M"),
                                                 "created": b.manifest["created"]})
        out = Summary()
        _stop(cancelled)
        if "settings" in parts:
            community = _restore_settings(b, j, out, community)
        for part, fn in (("linux", _restore_linux), ("exe", _restore_exe), ("maddog", _restore_maddog),
                         ("controls", _restore_controls), ("names", _restore_names), ("pictures", _restore_pictures),
                         ("converted", _restore_converted)):
            if part in parts:
                _stop(cancelled)
                fn(b, j, out, community, stage)
        for name, part in SAFETY_COPIES.items():
            dst = os.path.join(core.DATA_HOME, "backups", name)
            if part in parts and not os.path.exists(dst) and os.path.isfile(os.path.join(stage, "backups", name)):
                _put_file(j, os.path.join(stage, "backups", name), dst)
        _stop(cancelled)
        j.finish()
        shutil.rmtree(_undo_dir(), ignore_errors=True)
        os.rename(j.folder, _undo_dir())
    except BaseException as e:
        shutil.rmtree(stage, ignore_errors=True)   # first: putting files back may need the room
        if j:
            j.after = None
            try:
                j.undo(community)
            except BackupError as bad:
                raise Incomplete(f"restoring stopped ({e}), and {bad}") from e
            finally:
                core.community_path(refresh=True)
        if isinstance(e, OSError):
            raise BackupError(f"restoring failed, so everything was put back as it was ({e})") from e
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    core.community_path(refresh=True)
    installed = _installed(community)
    out.missing = [a for a in b.manifest["addons"] if a["name"] not in installed]
    return out


def _count(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def _copy(src, dst, how):
    """Copy over `dst` in one step; a failure (a full disk) leaves no part file behind."""
    tmp = dst + ".mlm-tmp"
    try:
        how(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _put_file(j, src, dst, **kw):
    j.track(dst, **kw)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    _copy(src, dst, shutil.copyfile)


def _put_text(j, dst, text, **kw):
    j.track(dst, **kw)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    core.write_atomic(dst, text)


def usable_community(path):
    """A Community folder from a backup is only used if it exists on this computer."""
    return bool(path) and os.path.basename(path.rstrip("/")).lower() == "community" and os.path.isdir(path)


def _restore_settings(b, j, out, community):
    s = b.settings
    j.track(core.SETTINGS_FILE)
    change = {"profiles": s.get("profiles"), "picture_size": s.get("picture_size"), "sort": s.get("sort")}
    if s.get("keep_previous"):
        change["keep_previous"] = True
    if s.get("installed"):   # added to the dates known here; the later install of the two counts
        here = core.load_settings().get("installed")
        here = dict(here) if isinstance(here, dict) else {}
        for name, when in s["installed"].items():
            here[name] = max(when, here.get(name, 0))
        change["installed"] = here
    path = s.get("community_path")
    if usable_community(path) and (path == community or not core.folder_risk(path)):
        change["community_path"] = community = path
    elif usable_community(path):
        out.notes.append(f"The backup's Community folder ({path}) isn't inside a sim Packages folder, "
                         "so the one in use was kept. To use it, choose it in Preferences")
    elif path:
        out.notes.append(f"The backup's Community folder ({path}) isn't on this computer, so the one in "
                         "use was kept")
    core.save_settings(**change)
    if b.history:                   # added to what is here
        j.track(history._file())
        history.add_all(b.history)
    n = len(s.get("profiles", {}))
    out.done.append("Settings" + (f" and {_count(n, 'add-on profile')}" if n else ""))
    return community


def _note_missing(out, programs):
    gone = [p.name for p in programs if not p.found]
    if gone:
        out.notes.append("In the list, but the program isn't on this computer: " + ", ".join(gone))


def _restore_linux(b, j, out, community, stage):
    j.track(core.SETTINGS_FILE)
    core.save_settings(linux_programs=b.settings["linux_programs"])
    out.done.append(_count(b.counts["linux"], "Linux side program"))
    _note_missing(out, [p for p in b.programs if p.linux])


def _restore_controls(b, j, out, community, stage):
    """Added to what is here: a note in the backup wins over one for the same layout, no check-up is lost."""
    if b.notes:
        j.track(controls._notes_file())
        files = {n["file"] for n in b.notes}
        controls.save_notes([n for n in controls.load_notes() if n["file"] not in files] + b.notes)
        out.done.append(_count(len(b.notes), "control layout note"))
    if b.checkups:
        j.track(controllers._results_file())
        here = controllers.results()
        both = here + [r for r in b.checkups if r not in here]
        controllers._write(sorted(both, key=lambda r: r["when"], reverse=True))
        out.done.append(_count(len(b.checkups), "controller check-up"))
    if b.axes:
        j.track(controllers._names_file())
        here = controllers.all_axis_names()
        controllers.write_axis_names({**here, **{c: {**here.get(c, {}), **got} for c, got in b.axes.items()}})
        out.done.append(_count(sum(map(len, b.axes.values())), "control name"))
    if b.stops:                     # only to the saved ones: the aircraft's own file is left alone
        j.track(throttles._saved_file())
        names_here = {(s["package"], s["name"]) for s in b.stops}
        throttles.write_saved(b.stops + [s for s in throttles.saved() if (s["package"], s["name"]) not in names_here])
        out.done.append(_count(len(b.stops), "saved throttle calibration"))


def _restore_exe(b, j, out, community, stage):
    path = companions.exe_xml(community)
    if not path or not os.path.isdir(os.path.dirname(path)):
        out.notes.append("exe.xml wasn't restored: the sim's settings folder wasn't found")
        return
    _put_file(j, os.path.join(stage, "sim", "exe.xml"), path)
    mine = exe_programs(b.exe, community)
    out.done.append(f"The list of programs MSFS starts ({len(mine)})")
    _note_missing(out, mine)


def _restore_maddog(b, j, out, community, stage):
    """Only the values are restored, into the installed file: an updated Maddog X may have
    settings the old file doesn't know."""
    path = maddog_ini(community)
    if not path:
        out.notes.append("The Maddog X isn't installed, so its settings weren't restored")
        return
    now = core.read_ini_values(path)
    old = core.read_ini_values(os.path.join(stage, "sim", "maddogx.ini"))
    change = {k: v for k, v in old.items() if k in now and now[k] != v and (_text(v) or not v)}
    if change:
        pkg = core.find_package(core.MADDOG_PKG, community)
        at = (core.MADDOG_PKG, pkg)
        for p in (path, os.path.join(pkg, "layout.json")):
            j.track(p, pkg=at, group="maddog")
        keep = os.path.join(core.DATA_HOME, "backups")
        j.track(os.path.join(keep, "maddogx.ini.original"))
        core.write_ini_values(path, change, backup_dir=keep)
        core.update_layout_entry(pkg, "Data/maddogx.ini")
    out.done.append("Maddog X settings")


def _inside(root, rel):
    """True if the path stays in the package, also when folders in it are links."""
    real = os.path.realpath(root)
    return os.path.realpath(os.path.join(root, rel)).startswith(real + os.sep)


def _restore_names(b, j, out, community, stage):
    done, gone = 0, []
    for rec in b.names:
        root = core.find_package(rec["package"], community)
        s = root and _subject(root, rec)
        if not s or s.current is None and rec["had_key"] or not os.path.isfile(s.path) or not _inside(root, rec["file"]):
            gone.append(f"{rec['renamed_to']} ({rec['package']})")
            continue
        group, at = f"name {rec['package']}/{rec['file']}", (rec["package"], root)
        j.track(s.path, pkg=at, group=group)
        j.track(s.record_path, group=group)
        if rec["file"] != "manifest.json":
            j.track(os.path.join(root, "layout.json"), pkg=at)
        if s.current == rec["renamed_to"]:
            if s.original is None:          # still renamed, only the app's note of the original is gone
                _put_text(j, s.record_path, json.dumps(rec, indent=2))
        else:                               # rename() keeps the name an updated add-on has now
            if s.current is None:
                s.current = rec["original"]
            names.rename(s, rec["renamed_to"])
        done += 1
    if done:
        out.done.append(_count(done, "changed name"))
    if gone:
        out.notes.append("Not renamed, because the add-on isn't installed: " + ", ".join(gone))


def _restore_pictures(b, j, out, community, stage):
    home = os.path.join(core.DATA_HOME, "pictures")
    kept = os.path.join(stage, "pictures")
    for d, _, files in os.walk(kept):           # the user's own images: choices for later too
        rel = os.path.relpath(d, kept)
        if os.path.basename(d) in ("mine", "_download"):
            for f in files:
                if not os.path.exists(os.path.join(home, rel, f)):
                    _put_file(j, os.path.join(d, f), os.path.join(home, rel, f))
    done, gone = 0, []
    installed = _installed(community)
    for key, p in b.manifest["pictures"].items():
        pkg = installed.get(p["package"])
        root = pkg and _picture_root(pkg, key)
        if not root or not _restore_picture(j, key, p, pkg, root, os.path.join(home, key, "original"),
                                            os.path.join(kept, key, "original"), os.path.join(stage, "applied", key)):
            gone.append(p["package"])
            continue
        done += 1
    if done:
        out.done.append(_count(done, "chosen picture"))
    if gone:
        out.notes.append("No picture set, because the add-on or livery isn't installed: "
                         + ", ".join(sorted(set(gone))))


def _restore_picture(j, key, p, pkg, root, orig, old_orig, applied):
    """Put one picture back in its package and keep the right originals for Restore Original:
    the files the package has now, unless those are already the chosen picture (the app's data was
    lost, not the package); then the originals from the backup."""
    group, at = f"picture {key}", (p["package"], pkg)
    writes = []                                 # (path in the package, the picture for it)
    for name in p["targets"]:
        rel, new = name, os.path.join(applied, *name.split("/"))
        real = core._ci(pkg, *name.split("/"))
        if real:
            rel = os.path.relpath(real, pkg).replace(os.sep, "/")
        elif name.split("/")[0].lower() != "contentinfo":
            # a file the picture change added: only where its livery folder still exists
            up = os.path.dirname(os.path.dirname(name))
            if not up or not os.path.isdir(os.path.join(pkg, up)):
                continue
        if _inside(pkg, rel):
            writes.append((rel, new))
    if not any(root == "." or r == root or r.startswith(root + "/") for r, _ in writes):
        return False
    by_name = os.path.isdir(orig) and not os.path.exists(os.path.join(orig, ".targets"))
    if not by_name:                             # (old-style originals here already: leave them be)
        targets = core.read_text(os.path.join(orig, ".targets")).splitlines()
        existed = core.read_text(os.path.join(orig, ".existed")).splitlines()
        for rel, new in writes:
            if rel in targets:
                continue
            targets.append(rel)
            src = j.before(os.path.join(pkg, rel))
            if src and _digest(src) == _digest(new) and os.path.isdir(old_orig):
                src = _kept_original(old_orig, rel)
            if src:
                existed.append(rel)
                _put_file(j, src, os.path.join(orig, "files", *rel.split("/")), group=group)
        _put_text(j, os.path.join(orig, ".targets"), "\n".join(targets), group=group)
        _put_text(j, os.path.join(orig, ".existed"), "\n".join(existed), group=group)
    j.track(os.path.join(pkg, "layout.json"), pkg=at)
    for rel, new in writes:
        _put_file(j, new, os.path.join(pkg, *rel.split("/")), pkg=at, group=group)
    core.update_layout_files(pkg, [r for r, _ in writes])
    return True


def _restore_converted(b, j, out, community, stage):
    src = os.path.join(stage, "converted")
    done, have, alone = 0, 0, []
    for package in sorted(os.listdir(src)):
        rec = _clean_record(core.read_json(os.path.join(src, package, "record.json")), package)
        dst = os.path.join(convert.keep_home(), package)
        if not rec or not os.path.isdir(os.path.join(src, package, "original", rec["original"])):
            continue
        installed = core.find_package(package, community)
        if os.path.exists(dst) or (not installed and core.find_package(rec["original"], community)):
            have += 1                           # kept here already, or installed in its 2020 form
            continue
        with open(os.path.join(src, package, "record.json"), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=2)
        j.track(dst, tree=True)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(os.path.join(src, package), dst)
        done += 1
        if not installed:
            alone.append(package)
    if done:
        out.done.append(_count(done, "original of a converted livery", "originals of converted liveries"))
    if have:
        out.notes.append(f"{_count(have, 'converted original')} already here, left as "
                         f"{'it is' if have == 1 else 'they are'}")
    if alone:
        out.notes.append("The original is kept again, but the converted livery isn't installed: " + ", ".join(alone))
