"""Community-folder model for MSFS 2024 (Steam/Proton): scan, install and remove liveries.

Package kinds an archive can contain:
  * native package    - manifest.json at its root (any aircraft); copied in, layout fixed
  * maddog bare       - livery.cfg + texture.* folder for the native Maddog (made for
                        Leonardo's Maddog Manager); wrapped into a package
  * maddog legacy     - 2020-style Maddog package (aircraft.cfg, base_container
                        ..\\MaddogX20th[83|88], DDS textures); converted to native
"""
import contextlib
import configparser
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field

from . import ktx

STEAM_APPID = "2537590"   # Microsoft Flight Simulator 2024 on Steam
ROAMING_REL = "drive_c/users/steamuser/AppData/Roaming/Microsoft Flight Simulator 2024"
CONFIG_HOME = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "msfs-mod-manager")
SETTINGS_FILE = os.path.join(CONFIG_HOME, "settings.json")
MADDOG_PKG = "lsh-maddogx-aircraft"
MADDOG_AIRCRAFT = "MaddogX20thNV"
MADDOG_VARIANTS = {"MADDOGX20TH": "MD82", "MADDOGX20TH83": "MD83", "MADDOGX20TH88": "MD88"}
VARIANT_LABEL = {"MD82": "MD-82", "MD83": "MD-83", "MD88": "MD-88", "": "All variants"}
ALLOWED_JUNK = {"msfslayoutgenerator.exe"}  # bundled by many authors; never needed here
# programs that would run on the PC. (.js is fine: MSFS panels run it inside the sim's UI.)
SCRIPT_EXT = {".bat", ".cmd", ".ps1", ".vbs", ".sh"}                      # small scripts: offered plainly
PROGRAM_EXT = {".exe", ".dll", ".msi", ".scr", ".com", ".jar", ".lnk"}     # programs: a stronger warning
FORBIDDEN_EXT = SCRIPT_EXT | PROGRAM_EXT
ARCHIVE_EXT = (".zip", ".rar", ".7z")
DATA_HOME = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "msfs-mod-manager")
CACHE_HOME = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "msfs-mod-manager")

# friendlier names for aircraft folders we know about
AIRCRAFT_NAMES = {
    "MADDOGX20THNV": "Fly the Maddog X (MD-80)",
    "FLYBYWIRE_A320_NEO": "FlyByWire A32NX",
    "TU154M": "Tupolev Tu-154M",
    "TU154M_NATIVE": "Tupolev Tu-154M",
}


class InstallError(Exception):
    pass


# ---------------------------------------------------------------- paths

def steam_roots():
    """Steam installs: native, Flatpak, and the ~/.steam links. Existing ones only, no duplicates."""
    home = os.path.expanduser("~")
    cands = [
        os.path.join(home, ".local/share/Steam"),
        os.path.join(home, ".steam/steam"),
        os.path.join(home, ".steam/root"),
        os.path.join(home, ".var/app/com.valvesoftware.Steam/.local/share/Steam"),
        os.path.join(home, ".var/app/com.valvesoftware.Steam/data/Steam"),
    ]
    out, seen = [], set()
    for c in cands:
        if os.path.isdir(os.path.join(c, "steamapps")):
            real = os.path.realpath(c)
            if real not in seen:
                seen.add(real)
                out.append(c)
    return out


def _vdf_paths(vdf_text):
    """Library paths from libraryfolders.vdf, with the app ids each one holds."""
    libs, cur = [], None
    for line in vdf_text.splitlines():
        m = re.match(r'\s*"path"\s*"(.*)"', line)
        if m:
            cur = {"path": m.group(1).replace("\\\\", "\\"), "apps": set()}
            libs.append(cur)
            continue
        m = re.match(r'\s*"(\d+)"\s*"\d+"', line)
        if m and cur is not None:
            cur["apps"].add(m.group(1))
    return libs


def steam_libraries():
    """Every Steam library folder, the one holding MSFS 2024 first."""
    libs, seen = [], set()
    for root in steam_roots():
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        found = _vdf_paths(read_text(vdf)) or [{"path": root, "apps": set()}]
        for lib in found:
            path = lib["path"]
            if not os.path.isdir(os.path.join(path, "steamapps")):
                continue
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            libs.append((STEAM_APPID not in lib["apps"], path))
        if not found:
            libs.append((True, root))
    return [p for _, p in sorted(libs, key=lambda t: t[0])]


def find_prefix():
    """The Proton prefix MSFS 2024 runs in, or None."""
    for lib in steam_libraries():
        pfx = os.path.join(lib, "steamapps", "compatdata", STEAM_APPID, "pfx")
        if os.path.isdir(os.path.join(pfx, ROAMING_REL)):
            return pfx
    return None


def write_atomic(path, data):
    """Replace a file with `data` (str or bytes) all at once: a full disk or a crash leaves the
    old file whole, and nothing half-written behind."""
    real = os.path.realpath(path)
    tmp = real + ".mlm-tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data.encode("utf-8", "surrogateescape") if isinstance(data, str) else data)
        os.replace(tmp, real)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def load_settings():
    s = read_json(SETTINGS_FILE)
    return s if isinstance(s, dict) else {}


def save_settings(**changes):
    s = load_settings()
    s.update(changes)
    s = {k: v for k, v in s.items() if v not in (None, "")}
    os.makedirs(CONFIG_HOME, exist_ok=True)
    write_atomic(SETTINGS_FILE, json.dumps(s, indent=2))


def detect_community_path():
    """Community folder found automatically: UserCfg.opt's InstalledPackagesPath inside the
    MSFS 2024 Proton prefix (any Steam library), mapped from its Windows path."""
    pfx = find_prefix()
    if not pfx:
        return None
    roaming = os.path.join(pfx, ROAMING_REL)
    raw = read_text(os.path.join(roaming, "UserCfg.opt"))
    m = re.search(r'^\s*InstalledPackagesPath\s+"([^"]+)"', raw, re.M)
    if m:
        win = m.group(1)
        if re.match(r"^[A-Za-z]:\\", win):
            if win[0].lower() == "c":
                drive_root = os.path.join(pfx, "drive_c")
            else:  # other drives are symlinks Wine keeps in dosdevices
                drive_root = os.path.join(pfx, "dosdevices", win[0].lower() + ":")
            path = os.path.join(drive_root, win[3:].replace("\\", "/"), "Community")
            if os.path.isdir(path):
                return path
    path = os.path.join(roaming, "Packages", "Community")
    return path if os.path.isdir(path) else None


_community_cache = None


def community_path(refresh=False):
    """The Community folder to use: the one set in settings, else the detected one."""
    global _community_cache
    if _community_cache and not refresh:
        return _community_cache
    chosen = load_settings().get("community_path")
    if chosen and os.path.isdir(chosen):
        _community_cache = chosen
    else:
        _community_cache = detect_community_path() or ""
    return _community_cache


_SIM_CONTENT = ("official", "official2020", "official2024", "streamedpackages")


def _user_folders():
    """Documents, Downloads and Desktop, under their usual and their localised names."""
    home = os.path.expanduser("~")
    config = os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config"))
    found = [os.path.join(home, n) for n in ("Documents", "Downloads", "Desktop")]
    for base in (os.path.join(home, ".config"), config):
        for m in re.finditer(r'^XDG_(?:DOCUMENTS|DOWNLOAD|DESKTOP)_DIR="([^"]+)"',
                             read_text(os.path.join(base, "user-dirs.dirs")), re.M):
            found.append(m.group(1).replace("$HOME", home))
    return {os.path.realpath(p) for p in found}


def _is_drive_root(path):
    parent = os.path.dirname(path)
    return (os.path.ismount(path) or parent in ("/mnt", "/media", "/var/mnt")
            or os.path.dirname(parent) in ("/media", "/run/media", "/var/run/media")
            or bool(re.search(r"/drive_[a-z]$", path)))


def folder_risk(path):
    """How careful to be with a folder chosen as Community:
    "refuse" (the home folder, a whole drive, Documents and the like: the app would be filing
    add-ons among personal files), "unusual" (not inside a sim Packages folder) or ""."""
    real = os.path.realpath(path)
    home = os.path.realpath(os.path.expanduser("~"))
    if real == "/" or home == real or home.startswith(real + os.sep) or _is_drive_root(real) \
            or real in _user_folders():
        return "refuse"
    detected = detect_community_path()
    if detected and os.path.realpath(detected) == real:
        return ""
    parent = os.path.dirname(real)
    if os.path.basename(parent).lower() == "packages":
        return ""
    try:
        with os.scandir(parent) as entries:
            if any(e.name.lower() in _SIM_CONTENT and e.is_dir() for e in entries):
                return ""
    except OSError:
        pass
    return "unusual"


COMMUNITY2024 = "Community2024"


def community2024_path(community=None):
    """The 2024-only add-on folder (Sim Update 4 and later): Community2024, next to Community.
    MSFS 2024 reads both; MSFS 2020 ignores this one. Returned even if it doesn't exist yet."""
    community = community or community_path()
    return os.path.join(os.path.dirname(community.rstrip("/")), COMMUNITY2024) if community else ""


def is_2024_folder(folder):
    """True for Community2024 and its switched-off holding folder."""
    return os.path.basename(folder.rstrip("/")).lower() in (COMMUNITY2024.lower(), COMMUNITY2024.lower() + "-disabled")


def addon_folders(community=None):
    """[(folder, enabled)]: Community, Community2024 and their switched-off holding folders."""
    community = community or community_path()
    if not community:
        return []
    c24 = community2024_path(community)
    return [(community, True), (c24, True), (disabled_path(community), False), (disabled_path(c24), False)]


def find_package(name, community=None):
    """Where the package folder `name` is (any of the add-on folders), or ''."""
    for folder, _ in addon_folders(community):
        p = os.path.join(folder, name)
        if os.path.isdir(p):
            return p
    return ""


def windows_path(path, prefix=None):
    """How a path inside the MSFS prefix looks to Windows programs (C:\\…), or ''."""
    prefix = prefix or find_prefix()
    if not prefix:
        return ""
    drive_c = os.path.realpath(os.path.join(prefix, "drive_c"))
    real = os.path.realpath(path)
    if real == drive_c or real.startswith(drive_c + os.sep):
        return "C:\\" + os.path.relpath(real, drive_c).replace(os.sep, "\\")
    return ""


def maddog_base(community=None):
    return os.path.join(community or community_path(), MADDOG_PKG, "SimObjects", "Airplanes", MADDOG_AIRCRAFT)


def maddog_installed(community=None):
    return os.path.isdir(maddog_base(community))


def _sim_in_proc():
    try:
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    with open(f"/proc/{pid}/cmdline", "rb") as fh:
                        if b"FlightSimulator2024" in fh.read():
                            return True
                except OSError:
                    continue
    except OSError:
        pass
    return False


def _sim_in_steam_log(text):
    """From Steam's gameprocess_log: is MSFS 2024 still running at the end of the log?"""
    state = False
    for line in text.splitlines():
        if STEAM_APPID not in line:
            continue
        if "Remove " + STEAM_APPID + " from running list" in line:
            state = False
        elif "adding PID" in line or ("Add " + STEAM_APPID) in line:
            state = True
    return state


def sim_running():
    """True if MSFS 2024 is running. Looks at processes first; inside the Flatpak sandbox (where other
    processes are hidden) it reads Steam's own game-process log instead."""
    if _sim_in_proc():
        return True
    for root in steam_roots():
        log = os.path.join(root, "logs", "gameprocess_log.txt")
        try:
            with open(log, "rb") as fh:
                fh.seek(max(0, os.path.getsize(log) - 256 * 1024))
                if _sim_in_steam_log(fh.read().decode("utf-8", "replace")):
                    return True
        except OSError:
            continue
    return False


# ---------------------------------------------------------------- cfg helpers

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\ufeff"))


def cfg_value(raw, key):
    m = re.search(rf"^\s*{re.escape(key)}\s*=\s*\"?([^\"\r\n;]*)\"?", raw, re.M | re.I)
    return m.group(1).translate(_INVISIBLE).strip() if m else ""


def read_text(path):
    try:
        with open(path, errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


SHORT_NAMES = {
    "MADDOGX20THNV": "Maddog X",
    "FLYBYWIRE_A320_NEO": "A32NX",
    "TU154M": "Tu-154M",
    "TU154M_NATIVE": "Tu-154M",
}


def short_aircraft(folder):
    """Compact name for filter tabs."""
    if folder.upper() in SHORT_NAMES:
        return SHORT_NAMES[folder.upper()]
    name = pretty_aircraft(folder)
    return name if len(name) <= 18 else name[:17] + "…"


def pretty_aircraft(folder):
    return AIRCRAFT_NAMES.get(folder.upper(), folder.replace("_", " "))


# ---------------------------------------------------------------- data

@dataclass
class Livery:
    aircraft: str            # aircraft folder the livery attaches to (native) or base container (legacy)
    name: str
    registration: str
    airline: str
    package: str             # Community package folder name
    path: str                # livery folder (native) / aircraft.cfg folder (legacy)
    thumbnail: str = ""
    variant: str = ""        # Maddog: MD82/MD83/MD88, "" = all
    builtin: bool = False
    legacy: bool = False     # old-style livery (base_container); for the Maddog this means unconverted
    extra: dict = field(default_factory=dict)
    enabled: bool = True     # False: its package is switched off (in Community-disabled)
    folder: str = ""         # the folder holding its package (Community, Community2024, …-disabled)

    @property
    def pkg_path(self):
        return os.path.join(self.folder, self.package) if self.folder else find_package(self.package)

    @property
    def only2024(self):
        """In Community2024: loaded by MSFS 2024 only."""
        return bool(self.folder) and is_2024_folder(self.folder)

    @property
    def aircraft_label(self):
        return pretty_aircraft(self.aircraft)

    @property
    def is_maddog(self):
        return self.aircraft.upper() == MADDOG_AIRCRAFT.upper() or self.aircraft.upper() in MADDOG_VARIANTS


def _thumb(folder):
    for sub in ("thumbnail", "."):
        for name in ("thumbnail.png", "thumbnail.jpg", "thumbnail_side.png", "thumbnail_small.jpg", "thumbnail_small.png"):
            for cand in glob.glob(os.path.join(folder, sub, "*")):
                if os.path.basename(cand).lower() == name:
                    return cand
    return ""


def _ci(parent, *names):
    """Case-insensitive path join (packages use both Airplanes and AirPlanes)."""
    cur = parent
    for n in names:
        try:
            match = next((e for e in os.listdir(cur) if e.lower() == n.lower()), None)
        except OSError:
            return None
        if match is None:
            return None
        cur = os.path.join(cur, match)
    return cur


def _is_aircraft_package(airplanes):
    """True if the package ships an aircraft itself (not only liveries for one)."""
    for ac in os.listdir(airplanes):
        acdir = os.path.join(airplanes, ac)
        if not os.path.isdir(acdir):
            continue
        cfg = _ci(acdir, "aircraft.cfg")
        if cfg and not cfg_value(read_text(cfg), "base_container"):
            return True
        # native modular aircraft define their variants in presets/ (livery packs may
        # override common/ files, which doesn't make them the aircraft)
        if _ci(acdir, "presets"):
            return True
    return False


def scan(community=None):
    """All liveries in Community and Community2024 (native and legacy, every aircraft)."""
    community = community or community_path()
    out = _scan_folder(community)
    c24 = community2024_path(community)
    if c24 and os.path.isdir(c24):
        out += _scan_folder(c24)
    return out


def _scan_folder(community, only=None):
    """The liveries in one add-on folder (or just in its package `only`, even a hidden staging one)."""
    out = []
    try:
        packages = [only] if only else sorted(os.listdir(community))
    except OSError:
        return out
    for pkg in packages:
        root = os.path.join(community, pkg)
        if (pkg.startswith(".") and not only) or not os.path.isdir(root):
            continue
        airplanes = _ci(root, "SimObjects", "Airplanes")
        if not airplanes or not os.path.isdir(airplanes):
            continue
        ships_aircraft = _is_aircraft_package(airplanes)
        for ac in sorted(os.listdir(airplanes)):
            acdir = os.path.join(airplanes, ac)
            # native modular liveries: <aircraft>/liveries/<creator>/<name>/livery.cfg
            for cfg in sorted(glob.glob(os.path.join(acdir, "liveries", "*", "*", "livery.cfg"))):
                d = os.path.dirname(cfg)
                raw = read_text(cfg)
                tag = cfg_value(raw, "required_tags").upper()
                out.append(Livery(
                    aircraft=ac, name=cfg_value(raw, "name") or os.path.basename(d),
                    registration=cfg_value(raw, "atc_id"), airline=cfg_value(raw, "icao_airline"),
                    package=pkg, path=d, thumbnail=_thumb(d),
                    variant=tag if tag in VARIANT_LABEL else "",
                    builtin=ships_aircraft, folder=community))
            # legacy liveries: <name>/aircraft.cfg with [VARIATION] base_container
            cfg = _ci(acdir, "aircraft.cfg")
            raw = read_text(cfg) if cfg else ""
            base = cfg_value(raw, "base_container")
            if base:
                target = base.replace("/", "\\").split("\\")[-1]
                tex = cfg_value(raw, "texture")
                tdir = (_ci(acdir, "texture." + tex) if tex else None) or acdir
                out.append(Livery(
                    aircraft=target, name=cfg_value(raw, "ui_variation") or cfg_value(raw, "title") or ac,
                    registration=cfg_value(raw, "atc_id"), airline=cfg_value(raw, "icao_airline"),
                    package=pkg, path=acdir, thumbnail=_thumb(tdir),
                    variant=MADDOG_VARIANTS.get(target.upper(), ""), legacy=True, builtin=ships_aircraft,
                    folder=community))
    return out


def scan_all(community=None):
    """scan(), plus the liveries in switched-off packages (enabled=False)."""
    community = community or community_path()
    out = []
    for folder, enabled in addon_folders(community):
        if os.path.isdir(folder):
            for lv in _scan_folder(folder):
                lv.enabled = enabled
                out.append(lv)
    return out


def scan_package(pkg_path):
    """Liveries inside a single package folder."""
    parent, name = os.path.split(pkg_path.rstrip("/"))
    return _scan_folder(parent, only=name)


def group_by_aircraft(liveries):
    groups = {}
    for lv in liveries:
        key = MADDOG_AIRCRAFT if lv.is_maddog else lv.aircraft
        groups.setdefault(key, []).append(lv)
    return dict(sorted(groups.items(), key=lambda kv: pretty_aircraft(kv[0]).lower()))


# ---------------------------------------------------------------- layout / manifest

def write_layout(pkg):
    content = []
    for d, _, files in os.walk(pkg):
        for f in files:
            full = os.path.join(d, f)
            rel = os.path.relpath(full, pkg).replace(os.sep, "/")
            if rel in ("layout.json", "manifest.json"):
                continue
            st = os.stat(full)
            content.append({"path": rel, "size": st.st_size,
                            "date": int((st.st_mtime + 11644473600) * 10_000_000)})
    content.sort(key=lambda e: e["path"])
    write_atomic(os.path.join(pkg, "layout.json"), json.dumps({"content": content}, indent=2))
    total = sum(e["size"] for e in content)
    mf = os.path.join(pkg, "manifest.json")
    m = read_json(mf)
    if isinstance(m, dict) and "total_package_size" in m:
        m["total_package_size"] = f"{total:020d}"
        write_atomic(mf, json.dumps(m, indent=2))
    return total


def layout_compare(pkg):
    """Compare a package's layout.json with its files the way the sim does on Windows, ignoring
    upper/lower case. Returns (missing, unlisted, wrong size) sorted path lists, or None if
    layout.json is missing or unreadable. Paths are as listed (missing, wrong size) or as on disk
    (unlisted)."""
    lay = read_json(os.path.join(pkg, "layout.json"))
    if not isinstance(lay, dict) or not isinstance(lay.get("content"), list):
        return None
    on_disk = {}
    for d, _, files in os.walk(pkg):
        for f in files:
            full = os.path.join(d, f)
            on_disk[os.path.relpath(full, pkg).replace(os.sep, "/").lower()] = full
    listed = set()
    missing, wrong = [], []
    for e in lay["content"]:
        if not isinstance(e, dict):
            continue
        rel = str(e.get("path", "")).replace("\\", "/")
        listed.add(rel.lower())
        full = on_disk.get(rel.lower())
        if full is None:
            missing.append(rel)
        elif os.path.getsize(full) != e.get("size"):
            wrong.append(rel)
    unlisted = [os.path.relpath(full, pkg).replace(os.sep, "/") for low, full in on_disk.items()
                if low not in listed and low not in ("layout.json", "manifest.json")]
    return sorted(missing), sorted(unlisted), sorted(wrong)


def layout_problems(pkg):
    """Paths in layout.json that are missing or the wrong size, plus files it doesn't list
    (letter case ignored, as on Windows)."""
    found = layout_compare(pkg)
    if found is None:
        return ["layout.json missing or unreadable"]
    missing, unlisted, wrong = found
    return ([f"missing: {r}" for r in missing] + [f"size differs: {r}" for r in wrong]
            + [f"not listed: {r}" for r in unlisted])


def write_manifest(pkg, title, creator, manufacturer="McDonnell Douglas"):
    m = {"dependencies": [], "content_type": "LIVERY", "title": title, "manufacturer": manufacturer,
         "creator": creator, "package_version": "0.1.0", "minimum_game_version": "1.7.35",
         "export_type": "Community", "builder": "Microsoft Flight Simulator 2024",
         "package_order_hint": "CUSTOM_SIMOBJECTS",
         "release_notes": {"neutral": {"LastUpdate": "", "OlderHistory": ""}},
         "total_package_size": "0" * 20}
    with open(os.path.join(pkg, "manifest.json"), "w") as fh:
        json.dump(m, fh, indent=2)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "livery"


# ---------------------------------------------------------------- extraction

def _extract_tools():
    tools = []
    for exe in ("7z", "7za", "7zz", "unrar", "bsdtar"):
        p = shutil.which(exe)
        if p:
            tools.append((exe, p))
    if shutil.which("flatpak"):
        tools.append(("peazip", "flatpak"))
    return tools


def extract(archive, dest, log=print):
    """Extract zip/rar/7z into dest. Nested archives are extracted in place afterwards."""
    os.makedirs(dest, exist_ok=True)
    low = archive.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/")
                target = os.path.realpath(os.path.join(dest, name))
                if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                    raise InstallError(f"unsafe path in archive: {info.filename}")
                if name.endswith("/"):
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
    else:
        last = None
        for kind, exe in _extract_tools():
            if kind in ("7z", "7za", "7zz"):
                cmd = [exe, "x", "-y", f"-o{dest}", archive]
            elif kind == "unrar":
                if not low.endswith(".rar"):
                    continue
                cmd = [exe, "x", "-o+", "-idq", archive, dest + "/"]
            elif kind == "bsdtar":
                cmd = [exe, "-xf", archive, "-C", dest]
            else:
                cmd = ["flatpak", "run", f"--filesystem={os.path.dirname(os.path.abspath(archive))}:ro",
                       f"--filesystem={dest}", "--command=/app/bin/7z", "io.github.peazip.PeaZip",
                       "x", "-y", f"-o{dest}", archive]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0:
                last = None
                break
            last = (r.stderr or r.stdout).strip()[-300:]
        else:
            raise InstallError("no tool available to open this archive (install 7z or unrar)")
        if last:
            raise InstallError(f"could not extract {os.path.basename(archive)}: {last}")
    # nested archives (e.g. a rar holding the livery zip plus readme files)
    for d, _, files in os.walk(dest):
        for f in files:
            if f.lower().endswith(ARCHIVE_EXT):
                inner = os.path.join(d, f)
                log(f"Opening inner archive {f}")
                extract(inner, os.path.join(d, os.path.splitext(f)[0] + ".__x"), log)
                os.remove(inner)


# ---------------------------------------------------------------- detection

@dataclass
class Found:
    kind: str     # "native", "maddog-bare", "maddog-legacy"
    path: str
    label: str
    aircraft: str = ""
    extra: dict = field(default_factory=dict)


def find_programs(root):
    """Relative paths (sorted) of scripts and programs under root, apart from the harmless layout
    generator."""
    bad = []
    for d, _, files in os.walk(root):
        for f in files:
            if f.lower() in ALLOWED_JUNK:
                continue
            if os.path.splitext(f)[1].lower() in FORBIDDEN_EXT:
                bad.append(os.path.relpath(os.path.join(d, f), root))
    return sorted(bad)


def check_safe(root):
    """Refuse sources carrying scripts or programs (apart from the harmless layout generator)."""
    bad = find_programs(root)
    if bad:
        raise InstallError("this download contains programs or scripts, so it was not installed "
                           "(install it without them to leave them out):\n  " + "\n  ".join(bad[:8]))


@dataclass
class Review:
    """What an install wants to ask the user about before going ahead."""
    name: str
    scripts: list = field(default_factory=list)     # relative paths
    programs: list = field(default_factory=list)
    aircraft: list = field(default_factory=list)    # (package label, aircraft folder, status, path)
    notes: list = field(default_factory=list)       # sentences about the liveries themselves

    @property
    def empty(self):
        return not (self.scripts or self.programs or self.aircraft or self.notes)


def review_text(review, can_switch_on=True):
    """(heading, body, buttons) for what an install found. buttons: [(response id, label)] after Cancel."""
    parts, extras = [], review.scripts + review.programs
    if review.programs:
        parts.append("This download contains programs. Add-ons shouldn't need them, so be careful: "
                     "they could be harmful on Windows, and nothing here will run them.")
    elif review.scripts:
        parts.append("This download contains small scripts. They are only for Windows, and nothing "
                     "here will run them.")
    if extras:
        shown = "\n".join("• " + e for e in extras[:8]) + (f"\n… and {len(extras) - 8} more" if len(extras) > 8 else "")
        parts.append(shown)
        parts.append("Install Without Them leaves these out of the installed copy. Your download "
                     "isn't changed.")
    for label, ac, st, _ in review.aircraft:
        name = pretty_aircraft(ac)
        parts.append((f"• {label}: the {name} is installed but switched off, so these liveries won't show."
                      if st == "off" else
                      f"• {label}: couldn't find the {name}. It may be missing, or the sim may stream it, "
                      "so these liveries may not show until it is installed."))
    off = any(st == "off" for _, _, st, _ in review.aircraft)
    miss = any(st == "missing" for _, _, st, _ in review.aircraft)
    if review.aircraft:
        parts.insert(len(parts) - len(review.aircraft), "Aircraft check:" if extras else "")
    parts += ["• " + n for n in review.notes]
    heading = ("Check this livery first" if review.notes and not extras and not review.aircraft else
               "Scripts and a missing aircraft" if extras and review.aircraft else
               "Programs in this download" if review.programs else
               "Scripts in this download" if extras else
               "Aircraft not found" if miss or not off else "Aircraft is switched off")
    install = "Install Without Them" if extras else "Install Anyway"
    if extras and review.aircraft:
        install = "Install Without Them, Anyway"
    buttons = [("install", install)]
    if off and can_switch_on:
        buttons.insert(0, ("switch-on", "Switch On and " + ("Install Without Them" if extras else "Install")))
    return heading, "\n\n".join(p for p in parts if p), buttons


class InstallCancelled(InstallError):
    pass


def _livery_aircraft(pkg):
    """Aircraft folder names a package has liveries for."""
    return [os.path.basename(os.path.dirname(p))
            for p in glob.glob(os.path.join(pkg, "SimObjects", "Airplanes", "*", "liveries"))]


def missing_aircraft(found, community):
    """Liveries in `found` whose aircraft isn't installed (or is switched off): list of
    (package label, aircraft folder, 'missing'|'off', path of the switched-off aircraft).
    Uses the Health Check's detection, so the two agree. An aircraft in the same download counts."""
    from . import health
    look = health.AircraftLookup(community, extra=[a for f in found if f.kind == "native"
                                                   for a in health._aircraft_folders(f.path)])
    out = []
    for f in found:
        if f.kind != "native":
            continue
        for ac in _livery_aircraft(f.path):
            st = look.status(ac)
            if st in ("missing", "off"):
                out.append((f.label, ac, st, look.off.get(ac.upper(), "")))
    return out


def livery_notes(found, community):
    """What could go wrong with the liveries in `found`, a sentence each. The Health Check has the
    same two checks for what is installed."""
    from . import health
    out = []
    for f in found:
        if f.kind != "native":
            continue
        names = health.nameless_liveries(f.path)
        if names:
            out.append(f"{f.label}: livery.cfg, the file that names a livery, is missing"
                       + (f" for {len(names)} liveries" if len(names) > 1 else "")
                       + ". The sim probably won't list it. Look for a newer download, or tell the author.")
        for ac, what in health.replaced_aircraft(f.path, community):
            out.append(f"{f.label}: brings its own {what} for the {pretty_aircraft(ac)}, used for every "
                       "livery. Your other liveries can look wrong or invisible while this one is switched on.")
    return out


def _leave_out(root, paths, work, log):
    """Make a copy of the download without `paths`. An extracted download is trimmed in place; a
    folder the user chose is copied, so the original is never changed. Returns the new root."""
    gone = {p.replace("\\", "/").lower() for p in paths}
    if root.startswith(work + os.sep):
        for p in paths:
            os.remove(os.path.join(root, p))
        return root
    new = os.path.join(work, "src-trimmed")

    def ignore(d, names):
        rel = os.path.relpath(d, root).replace(os.sep, "/")
        return [n for n in names if (n if rel == "." else f"{rel}/{n}").lower() in gone]
    shutil.copytree(root, new, ignore=ignore)
    return new


def detect(root):
    """Find installable things under an extracted download (or a folder)."""
    found, claimed = [], []

    def under_claimed(p):
        return any(p == c or p.startswith(c + os.sep) for c in claimed)

    for d, dirs, files in os.walk(root):
        dirs.sort()
        if under_claimed(d):
            continue
        lower = {f.lower(): f for f in files}
        if "manifest.json" in lower and os.path.isdir(os.path.join(d, "SimObjects")) or \
                ("manifest.json" in lower and "layout.json" in lower):
            m = read_json(os.path.join(d, lower["manifest.json"])) or {}
            aircraft = ""
            legacy_maddog = None
            for cfg in glob.glob(os.path.join(d, "SimObjects", "Airplanes", "*", "aircraft.cfg")):
                base = cfg_value(read_text(cfg), "base_container").replace("/", "\\").split("\\")[-1]
                if base.upper() in MADDOG_VARIANTS:
                    legacy_maddog = cfg
                aircraft = aircraft or base
            native = glob.glob(os.path.join(d, "SimObjects", "Airplanes", "*", "liveries"))
            if native:
                aircraft = os.path.basename(os.path.dirname(native[0]))
            if legacy_maddog and not native:
                found.append(Found("maddog-legacy", d, m.get("title") or os.path.basename(d), "MaddogX20thNV",
                                   {"cfg": legacy_maddog}))
            else:
                found.append(Found("native", d, m.get("title") or os.path.basename(d), aircraft,
                                   {"manifest": m}))
            claimed.append(d)
            continue
        if "livery.cfg" in lower and any(x.lower().startswith("texture.") for x in dirs):
            raw = read_text(os.path.join(d, lower["livery.cfg"]))
            found.append(Found("maddog-bare", d, cfg_value(raw, "name") or os.path.basename(d), "MaddogX20thNV"))
            claimed.append(d)
            continue
        # a legacy Maddog livery without manifest (rare): aircraft.cfg + texture.X
        if "aircraft.cfg" in lower:
            base = cfg_value(read_text(os.path.join(d, lower["aircraft.cfg"])), "base_container")
            base = base.replace("/", "\\").split("\\")[-1]
            if base.upper() in MADDOG_VARIANTS:
                found.append(Found("maddog-legacy", d, os.path.basename(d), "MaddogX20thNV",
                                   {"cfg": os.path.join(d, lower["aircraft.cfg"])}))
                claimed.append(d)
    return found


# ---------------------------------------------------------------- install

def tree_size(path):
    total = 0
    for d, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total


def _drop_junk(root):
    for d, _, files in os.walk(root):
        for f in files:
            if f.lower() in ALLOWED_JUNK:
                os.remove(os.path.join(d, f))


def check_space(where, needed, what="this"):
    """Refuse early when the drive doesn't have room (keeps 500 MB spare)."""
    try:
        free = shutil.disk_usage(where).free
    except OSError:
        return
    if needed + 500 * 1024 ** 2 > free:
        raise InstallError(f"not enough free space for {what}: needs {human_size(needed)}, "
                           f"{human_size(free)} free on that drive")


def _same_fs(a, b):
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _copy_tree(src, dst, progress=None, movable=False):
    """Put src's files at dst. Extracted downloads on the same drive are moved (instant);
    anything else is copied with progress."""
    if movable and _same_fs(src, os.path.dirname(dst)):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(src, dst)
        _drop_junk(dst)
        return
    total = tree_size(src) or 1
    check_space(os.path.dirname(dst), total, os.path.basename(src))
    done = [0]

    def ignore(_d, names):
        return [n for n in names if n.lower() in ALLOWED_JUNK]

    def copy(a, b):
        shutil.copy2(a, b)
        done[0] += os.path.getsize(b)
        if progress:
            progress(done[0] / total)
    shutil.copytree(src, dst, ignore=ignore, copy_function=copy)


def _same_livery_elsewhere(staged, community, name):
    """Packages (other than `name`) that already hold a livery with the same aircraft + registration,
    in Community or Community2024: {package name: its folder}."""
    new = {(lv.aircraft.upper(), lv.registration.upper()) for lv in scan_package(staged)
           if lv.registration}
    hits = {}
    for lv in scan(community):
        if lv.package != name and not lv.builtin and \
                (lv.aircraft.upper(), lv.registration.upper()) in new:
            hits.setdefault(lv.package, lv.pkg_path)
    return hits


def package_version(pkg):
    m = read_json(os.path.join(pkg, "manifest.json"))
    return str(m.get("package_version") or "").strip() if isinstance(m, dict) else ""


def _vkey(v):
    return [int(x) if x.isdigit() else x for x in re.split(r"[.\-+_ ]", v) if x != ""]


def compare_versions(old, new):
    """'newer', 'older', 'same' or '' (unknown)."""
    if not old or not new:
        return ""
    if old == new:
        return "same"
    try:
        a, b = _vkey(old), _vkey(new)
        return "newer" if b > a else "older" if b < a else "same"
    except TypeError:
        return ""


class AlreadyInstalled(InstallError):
    """Raised when a download is already installed; carries what an update would change."""

    def __init__(self, names, old="", new="", replaces="", dates=None):
        self.names, self.old, self.new = names, old, new
        self.replaces = replaces      # the package that would make way (its old version can be kept)
        self.change = compare_versions(old, new)
        self.dates = dates or ("", "")      # of the newest file, installed and new
        if dates and self.change in ("same", ""):
            self.change = "changed"         # other files under the same version number (or none)
        msg = "already installed as " + ", ".join(names)
        if self.change == "newer":
            msg += f" (update v{old} → v{new})"
        elif self.change == "older":
            msg += f" (installed v{old} is newer than this v{new})"
        elif self.change == "same":
            msg += f" (same version, v{new})"
        elif self.change == "changed":
            msg += " (same version number, but different files)"
        super().__init__(msg)


def _place(staged, community, name, replace, log, folder=None):
    """Move a staged package into place. A new one goes to `folder` (default Community); one that
    is already installed is replaced where it is (Community or Community2024, on or off): the old one goes to the trash,
    or with replace="keep" becomes its kept previous version."""
    dupes = _same_livery_elsewhere(staged, community, name)
    final, kept = os.path.join(folder or community, name), ""
    existing = next((os.path.join(f, name) for f, _ in addon_folders(community)
                     if os.path.exists(os.path.join(f, name))), "")
    if not replace and (dupes or existing):
        old = package_version(existing) if existing else ""
        new, dates = package_version(staged), None
        if existing and old == new:
            from . import previous
            if not previous.alike(existing, staged):
                dates = previous.files_date(existing), previous.files_date(staged)
        shutil.rmtree(staged, ignore_errors=True)
        raise AlreadyInstalled(sorted(set(list(dupes) + ([name] if existing else []))), old, new,
                               name if existing else "", dates)
    for d, path in sorted(dupes.items()):
        log(f"Replacing existing {d}")
        trash(path)
    if existing:
        old, new = package_version(existing), package_version(staged)
        if compare_versions(old, new) == "newer":
            log(f"Updating {name}: v{old} → v{new}")
        else:
            log(f"Replacing existing {name}")
        from . import history, previous
        other = old == new and not previous.alike(existing, staged)
        if replace == "keep":
            kept = previous.keep(existing, staged, community, log)
        if not kept:
            trash(existing)
        final = existing   # same folder as before: Community or Community2024, kept on or off
    os.makedirs(os.path.dirname(final), exist_ok=True)
    try:
        os.rename(staged, final)
    except OSError:
        if kept:
            os.rename(kept, final)
        raise
    if existing and other:
        history.tell(name, "files")
    return final


def install_native(found, community, replace, log, progress=None, relayout=False):
    name = os.path.basename(found.path.rstrip("/"))
    if name.endswith(".__x"):
        name = name[:-4]
    staged = os.path.join(community, f".mlm-staging-{name}")
    shutil.rmtree(staged, ignore_errors=True)
    _copy_tree(found.path, staged, progress, movable=found.extra.get("movable", False))
    probs = layout_problems(staged)
    if probs or relayout:
        if probs:
            log(f"Fixing file list ({len(probs)} problem{'s' if len(probs) != 1 else ''} in the author's layout.json)")
        write_layout(staged)
    return _place(staged, community, name, replace, log)


def _maddog_refs(community):
    base = maddog_base(community)
    common_tex = os.path.join(base, "common", "texture")
    leox = os.path.join(base, "liveries", "lsh", "I-LEOX")
    ext, inte = set(), set()
    for g in glob.glob(os.path.join(base, "common", "model", "*.gltf")):
        j = read_json(g) or {}
        names = {re.split(r"[\\/]", i.get("uri", ""))[-1].upper() for i in j.get("images", [])}
        (ext if "exterior" in os.path.basename(g).lower() else inte).update(names)
    leox_int = set()
    if os.path.isdir(os.path.join(leox, "texture.interior")):
        leox_int = {f.upper() for f in os.listdir(os.path.join(leox, "texture.interior"))}
    return common_tex, leox, ext, inte, leox_int


def _find_ref(stem, common_tex, leox):
    for d in (os.path.join(leox, "texture.exterior"), os.path.join(leox, "texture.interior"), common_tex):
        p = os.path.join(d, stem)
        if os.path.exists(p):
            return p
    s = stem.upper()
    role = ("BCW_BUMP.PNG.KTX2" if re.search(r"BUMP|NORM", s) else
            "BCW_METALLIC.PNG.KTX2" if re.search(r"METALLIC|COMP", s) else "BCW_ALBEDO.PNG.KTX2")
    return os.path.join(common_tex, role)


def _to_png(src, dst):
    if src.lower().endswith(".png"):
        shutil.copy(src, dst)
        return
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        GdkPixbuf.Pixbuf.new_from_file(src).savev(dst, "png", [], [])
    except Exception:
        tool = shutil.which("gdk-pixbuf-thumbnailer")
        if tool:
            subprocess.run([tool, "-s", "1024", src, dst], check=False)


def install_maddog_legacy(found, community, replace, log):
    """A 2020-format Maddog livery from a download: converted (the general converter)."""
    from . import convert
    if not maddog_installed(community):
        raise InstallError("the Fly the Maddog X is not installed in this Community folder")
    target = next((t for t in convert.targets(community) if t.folder.upper() == MADDOG_AIRCRAFT.upper()), None)
    if target is None:
        raise InstallError("the Fly the Maddog X's own livery wasn't found, so there's nothing to convert for")
    return convert.convert(found.extra["cfg"], target, community, replace, log,
                           original=found.path if os.path.isfile(os.path.join(found.path, "manifest.json")) else None,
                           move_original=False, root=found)


def _aircraft_image(found, staged, reg):
    """Load Manager files many authors ship next to the livery: <REG>.png (picture) and
    <REG>.mda (aircraft profile). They belong in the package's Aircrafts folder."""
    top = found.extra.get("root") or os.path.dirname(found.path)
    seen = set()
    dirs = [found.path, os.path.dirname(found.path)]
    for d, _, _ in os.walk(top):
        dirs.append(d)
    for d in dirs:
        for cand in glob.glob(os.path.join(d, "*")):
            stem, ext = os.path.splitext(os.path.basename(cand))
            ext = ext.lower()
            if ext in (".png", ".mda") and stem.upper() == reg.upper() and ext not in seen \
                    and os.path.isfile(cand):
                os.makedirs(os.path.join(staged, "Aircrafts"), exist_ok=True)
                shutil.copy(cand, os.path.join(staged, "Aircrafts", f"{reg}{ext}"))
                seen.add(ext)


def install_maddog_bare(found, community, replace, log):
    if not maddog_installed(community):
        raise InstallError("the Fly the Maddog X is not installed in this Community folder")
    raw = read_text(os.path.join(found.path, "livery.cfg"))
    reg = cfg_value(raw, "atc_id") or os.path.basename(found.path)
    pkg_name = f"community-maddogx-livery-{slug(reg)}"
    staged = os.path.join(community, f".mlm-staging-{pkg_name}")
    shutil.rmtree(staged, ignore_errors=True)
    liv = os.path.join(staged, "SimObjects", "Airplanes", MADDOG_AIRCRAFT, "liveries", "community", reg)
    log(f"Packaging {found.label} ({reg})")
    _copy_tree(found.path, liv)
    _aircraft_image(found, staged, reg)
    write_manifest(staged, f"Fly the Maddog X - {found.label}", "community")
    write_layout(staged)
    return _place(staged, community, pkg_name, replace, log)


def _work_dir(community):
    """Scratch folder on the same drive as Community, so finished files can be moved, not copied."""
    for parent in (os.path.join(os.path.dirname(community.rstrip("/")), ".mlm-work"), CACHE_HOME):
        try:
            os.makedirs(parent, exist_ok=True)
            return tempfile.mkdtemp(prefix="work-", dir=parent)
        except OSError:
            continue
    raise InstallError("couldn't create a work folder")


def _archive_size(archive):
    """Unpacked size of a zip (exact); for others, a cautious guess."""
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                return sum(i.file_size for i in zf.infolist())
    except (OSError, zipfile.BadZipFile):
        pass
    return int(os.path.getsize(archive) * 1.3)


def install(source, community=None, replace=False, log=print, progress=None, leave_out=False,
            decide=None):
    """Install every livery/package found in a download (archive or folder). Returns installed paths.
    replace: False raises AlreadyInstalled; True trashes what is replaced; "keep" keeps it (previous.py).
    progress(fraction) is called while files are copied; progress(None) means 'working'.

    Scripts and programs in the download are refused, unless leave_out is True (they are left out
    of the installed copy and never run; a folder you chose is not changed) or decide(review)
    returns True. decide is also asked when a livery's aircraft isn't installed (one question for
    both). Returning "switch-on" also turns on a switched-off aircraft. Without decide, a missing
    aircraft only gets a warning in the log."""
    community = community or community_path()
    if not os.path.isdir(community):
        raise InstallError(f"Community folder not found: {community}")
    progress = progress or (lambda f: None)
    work = _work_dir(community)
    try:
        movable = False
        if os.path.isdir(source):
            root = source
        elif source.lower().endswith(ARCHIVE_EXT):
            log(f"Opening {os.path.basename(source)}")
            progress(None)
            check_space(work, _archive_size(source), os.path.basename(source))
            root = os.path.join(work, "src")
            extract(source, root, log)
            movable = True
        else:
            raise InstallError("drop a .zip, .rar or .7z download, or a livery folder")
        found = detect(root)
        if not found:
            check_safe(root)
            raise InstallError("no livery or package was found in this download")
        extras = find_programs(root)
        missing, notes = missing_aircraft(found, community), livery_notes(found, community)
        switch_on = False
        if decide is None:
            for n in notes:
                log("⚠ " + n)
            for label, ac, st, _ in missing:
                log(f"⚠ {label}: the {pretty_aircraft(ac)} "
                    + ("is switched off" if st == "off" else "wasn't found") + " in Community")
        if extras and not leave_out and decide is None:
            check_safe(root)
        if decide is not None and (extras or missing or notes):
            review = Review(os.path.basename(source.rstrip("/")),
                            [e for e in extras if os.path.splitext(e)[1].lower() in SCRIPT_EXT],
                            [e for e in extras if os.path.splitext(e)[1].lower() in PROGRAM_EXT],
                            missing, notes)
            answer = decide(review)
            if not answer:
                raise InstallCancelled("not installed (you cancelled)")
            switch_on = answer == "switch-on"
            leave_out = bool(extras)
        if extras and leave_out:
            log(f"Leaving out {len(extras)} script{'s' if len(extras) != 1 else ''} or program"
                f"{'s' if len(extras) != 1 else ''} (never run, not installed): " + ", ".join(extras[:6])
                + (" …" if len(extras) > 6 else ""))
            root = _leave_out(root, extras, work, log)
            found = detect(root)
            if find_programs(root):
                raise InstallError("a program was left in the download, so it was not installed")
        _report_leftovers(root, found, log)
        installed = []
        for f in found:
            f.extra.setdefault("root", root)
            f.extra["movable"] = movable
            if f.kind == "native":
                log(f"Installing {f.label}")
                installed.append(install_native(f, community, replace, log, progress, relayout=bool(extras)))
            elif f.kind == "maddog-bare":
                installed.append(install_maddog_bare(f, community, replace, log))
            else:
                installed.append(install_maddog_legacy(f, community, replace, log))
        if switch_on:
            from . import health
            for label, ac, st, path in missing:
                if st == "off" and path:
                    log(f"Switching the {pretty_aircraft(ac)} on")
                    health._switch_on(path, community)
        from . import sorting
        sorting.record(installed)
        try:   # keep screenshots/posters that came with the download as picture choices
            from . import pictures
            pictures.keep_download_images(root, [f.path for f in found], installed)
        except Exception:   # pictures are a nice-to-have; never fail an install over them
            pass
        return installed
    finally:
        shutil.rmtree(work, ignore_errors=True)


def convert_installed(livery, community=None, log=print):
    """Convert an installed 2020-format livery; the original is kept so it can be reverted."""
    from . import convert
    return convert.convert_installed(livery, community, log)


# ---------------------------------------------------------------- remove

def trash(path):
    """Move to the desktop trash so it can be restored. Never deletes outright."""
    real = os.path.realpath(path)
    for folder, _ in addon_folders():
        add_ons = os.path.realpath(folder)
        if add_ons == real or add_ons.startswith(real.rstrip(os.sep) + os.sep):
            raise InstallError(f"{os.path.basename(real) or path} is an add-on folder itself, "
                               "so nothing was removed")
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
        Gio.File.new_for_path(path).trash(None)  # uses the trash portal when sandboxed
        if not os.path.exists(path):
            return
    except Exception:
        pass
    for cmd in (["gio", "trash", path], ["kioclient", "move", path, "trash:/"]):
        if shutil.which(cmd[0]):
            if subprocess.run(cmd, capture_output=True).returncode == 0 and not os.path.exists(path):
                return
    raise InstallError(f"couldn't move {os.path.basename(path)} to the trash, so nothing was removed")


@dataclass
class Removal:
    """A removal that can still be undone. Files wait in a hidden holding folder next to Community
    (same drive, so it's instant) until finish() sends them to the trash or deletes them."""
    label: str
    items: list = field(default_factory=list)   # (held path, original path)
    relayout: str = ""                          # package whose layout.json must follow the change
    done: bool = False

    def undo(self):
        if self.done:
            raise InstallError("this removal is already final")
        for held, orig in self.items:
            if os.path.exists(orig):
                raise InstallError(f"something new is already at {os.path.basename(orig)}")
        for held, orig in self.items:
            os.makedirs(os.path.dirname(orig), exist_ok=True)
            os.rename(held, orig)
        if self.relayout and os.path.isdir(self.relayout):
            write_layout(self.relayout)
        self._cleanup()
        self.done = True

    def finish(self, permanent=False):
        """Make it final: to the desktop trash (restorable there), or deleted for good."""
        if self.done:
            return
        for held, orig in self.items:
            if not os.path.exists(held):
                continue
            if permanent:
                shutil.rmtree(held, ignore_errors=True)
            elif os.path.isdir(os.path.dirname(orig)) and not os.path.exists(orig) and not (
                    self.relayout and os.path.exists(self.relayout) and orig.startswith(self.relayout + os.sep)):
                # put it back for an instant so the trash records where it really came from
                os.rename(held, orig)
                try:
                    trash(orig)
                except InstallError:
                    os.rename(orig, held)
                    raise
            else:
                trash(held)
        self._cleanup()
        self.done = True

    def _cleanup(self):
        for held, _ in self.items:
            try:
                os.rmdir(os.path.dirname(held))
            except OSError:
                pass


def held_dir(community=None):
    community = community or community_path()
    return os.path.join(os.path.dirname(community.rstrip("/")), ".mlm-removed")


def _hold(paths, community, label, relayout=""):
    r = Removal(label=label, relayout=relayout)
    base = held_dir(community)
    for p in paths:
        slot = tempfile.mkdtemp(prefix="r-", dir=_ensure(base))
        held = os.path.join(slot, os.path.basename(p.rstrip("/")))
        os.rename(p, held)
        r.items.append((held, p))
    if relayout and os.path.isdir(relayout):
        write_layout(relayout)
    return r


def _ensure(d):
    os.makedirs(d, exist_ok=True)
    return d


def finish_leftover_removals(community=None):
    """Send anything left in the holding folder (e.g. after a crash) to the trash."""
    base = held_dir(community)
    for slot in glob.glob(os.path.join(base, "r-*")):
        for item in os.listdir(slot):
            try:
                trash(os.path.join(slot, item))
            except InstallError:
                pass
        try:
            os.rmdir(slot)
        except OSError:
            pass


def remove(livery, community=None):
    """Remove a livery (undoable; see Removal). Its whole package goes if it holds nothing else."""
    community = community or community_path()
    if livery.builtin:
        raise InstallError("this livery comes with the aircraft itself and can't be removed on its own")
    pkg = livery.pkg_path if livery.folder else os.path.join(community, livery.package)
    others = [lv for lv in scan_package(pkg) if lv.path != livery.path]
    if not others:
        return _hold([pkg], community, livery.name)
    return _hold([livery.path], community, livery.name, relayout=pkg)


def _report_leftovers(root, found, log):
    """Say which parts of a download weren't installed (e.g. optional core-file patches)."""
    claimed = [f.path for f in found]
    skipped = {}
    for d, _, files in os.walk(root):
        if any(d == c or d.startswith(c + os.sep) for c in claimed):
            continue
        for f in files:
            if os.path.splitext(f)[1].lower() in (".txt", ".pdf", ".md", ".url", ".jpg", ".jpeg", ".png", ".rtf", ".htm", ".html"):
                continue
            top = os.path.relpath(d, root).split(os.sep)[0]
            skipped[top] = skipped.get(top, 0) + 1
    for top, n in sorted(skipped.items()):
        log(f"  not installed: {top} ({n} file{'s' if n != 1 else ''}, not a Community package)")


# ---------------------------------------------------------------- add-ons (any Community package)

CATEGORY_ORDER = ["Aircraft", "Liveries", "Scenery", "Utilities & Mods"]


@dataclass
class Package:
    name: str           # folder name
    path: str
    enabled: bool
    title: str
    creator: str
    version: str
    content_type: str
    category: str
    size: int
    liveries: int = 0
    thumbnail: str = ""

    @property
    def only2024(self):
        """In Community2024 (or its holding folder): loaded by MSFS 2024 only."""
        return is_2024_folder(os.path.dirname(self.path.rstrip("/")))


def disabled_path(community=None):
    """Holding folder for switched-off packages, next to Community, where MSFS doesn't look:
    Community-disabled, or Community2024-disabled for packages from Community2024."""
    community = community or community_path()
    name = COMMUNITY2024 + "-disabled" if is_2024_folder(community) else "Community-disabled"
    return os.path.join(os.path.dirname(community.rstrip("/")), name)


def _layout_size(pkg):
    lay = read_json(os.path.join(pkg, "layout.json"))
    if isinstance(lay, dict) and isinstance(lay.get("content"), list):
        return sum(int(e.get("size") or 0) for e in lay["content"])
    total = 0
    for d, _, files in os.walk(pkg):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total


def _category(pkg, manifest):
    ctype = str(manifest.get("content_type", "")).upper()
    airplanes = _ci(pkg, "SimObjects", "Airplanes")
    ships_aircraft = bool(airplanes) and _is_aircraft_package(airplanes)
    if ships_aircraft:
        return "Aircraft"
    if ctype == "LIVERY" or (airplanes and os.listdir(airplanes)):
        return "Liveries"
    if ctype in ("SCENERY", "AIRPORT") or _ci(pkg, "scenery") and not _ci(pkg, "html_ui"):
        return "Scenery"
    return "Utilities & Mods"


def _package_thumb(pkg, name):
    ci = _ci(pkg, "ContentInfo")
    if ci:
        for cand in glob.glob(os.path.join(ci, "*", "*")):
            if os.path.basename(cand).lower() in ("thumbnail.jpg", "thumbnail.png"):
                return cand
    return ""


def scan_packages(community=None):
    community = community or community_path()
    out = []
    livery_counts, livery_thumbs = {}, {}
    for lv in scan_all(community):
        key = lv.pkg_path
        livery_counts[key] = livery_counts.get(key, 0) + 1
        if lv.thumbnail:
            livery_thumbs.setdefault(key, lv.thumbnail)
    for folder, enabled in addon_folders(community):
        try:
            names = sorted(os.listdir(folder), key=str.lower)
        except OSError:
            continue
        for name in names:
            pkg = os.path.join(folder, name)
            if name.startswith(".") or not os.path.isdir(pkg):
                continue
            m = read_json(os.path.join(pkg, "manifest.json"))
            if not isinstance(m, dict):
                continue  # not a package (stray folder)
            cat = _category(pkg, m)
            if cat == "Liveries" and not livery_counts.get(pkg):
                cat = "Utilities & Mods"   # texture/engine mods that only override files
            out.append(Package(
                name=name, path=pkg, enabled=enabled,
                title=str(m.get("title") or name).translate(_INVISIBLE).strip(),
                creator=str(m.get("creator") or "").strip(), version=str(m.get("package_version") or ""),
                content_type=str(m.get("content_type") or ""), category=cat,
                size=_layout_size(pkg), liveries=livery_counts.get(pkg, 0),
                thumbnail=_package_thumb(pkg, name) or livery_thumbs.get(pkg, "")))
    return out


def set_enabled(pkg, enabled, community=None):
    """Enable/disable a package by moving it between its folder and that folder's holding folder:
    Community ↔ Community-disabled, Community2024 ↔ Community2024-disabled."""
    community = community or community_path()
    home = community2024_path(community) if pkg.only2024 else community
    dest_dir = home if enabled else disabled_path(home)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, pkg.name)
    if os.path.exists(dest):
        raise InstallError(f"a package named {pkg.name} is already {'enabled' if enabled else 'disabled'}")
    os.rename(pkg.path, dest)
    return dest


def remove_package(pkg, community=None):
    """Remove an add-on (undoable; see Removal)."""
    return _hold([pkg.path], community or community_path(), pkg.title)


# ---------------------------------------------------------------- profiles

def profiles():
    p = load_settings().get("profiles")
    return p if isinstance(p, dict) else {}


def save_profile(name, packages):
    """Remember which add-ons are on and off right now under `name`."""
    allp = profiles()
    allp[name] = {"enabled": sorted(p.name for p in packages if p.enabled),
                  "disabled": sorted(p.name for p in packages if not p.enabled)}
    save_settings(profiles=allp)


def delete_profile(name):
    allp = profiles()
    allp.pop(name, None)
    save_settings(profiles=allp or None)


def apply_profile(name, community=None):
    """Switch add-ons on/off to match a profile. Add-ons the profile doesn't know (installed later)
    are left as they are. Returns (number changed, names the profile lists that are gone)."""
    community = community or community_path()
    prof = profiles().get(name)
    if not prof:
        raise InstallError(f"no profile called {name}")
    want = {n: True for n in prof.get("enabled", [])}
    want.update({n: False for n in prof.get("disabled", [])})
    current = {p.name: p for p in scan_packages(community)}
    changed = 0
    for n, on in want.items():
        p = current.get(n)
        if p and p.enabled != on:
            set_enabled(p, on, community)
            changed += 1
    from . import history
    history.because(f"Profile “{name}”", "on")
    missing = sorted(n for n in want if n not in current)
    return changed, missing


# ---------------------------------------------------------------- Maddog X settings (maddogx.ini)

# (section, key, label, kind, extra). kind: "vol" 0-100 slider, "pct" 0-100 slider, "bool", "choice"
MADDOG_SETTINGS = [
    ("Cockpit Sound", [
        ("SOUND", "VolCockpit", "Cockpit ambience", "vol", None),
        ("SOUND", "VolEngineCockpit", "Engines (inside)", "vol", None),
        ("SOUND", "VolAC", "Air conditioning", "vol", None),
        ("SOUND", "VolRadioRack", "Radio rack fans", "vol", None),
        ("SOUND", "VolAPU", "APU", "vol", None),
        ("SOUND", "VolHYD", "Hydraulics", "vol", None),
        ("SOUND", "VolSwitches", "Switches", "vol", None),
        ("SOUND", "VolWarnings", "Warnings", "vol", None),
        ("SOUND", "VolAT", "Autothrottle", "vol", None),
        ("SOUND", "VolStbyHor", "Standby horizon", "vol", None),
    ]),
    ("Crew and Cabin", [
        ("SOUND", "VolCrew", "Crew voices", "vol", None),
        ("SOUND", "VolPNF", "First officer voice", "vol", None),
        ("SOUND", "VolCabin", "Cabin", "vol", None),
        ("SOUND", "VolBGMusic", "Boarding music", "vol", None),
        ("SYSTEM", "PNFCalls", "First officer callouts", "bool", None),
        ("SYSTEM", "VAMessages", "Flight attendant announcements", "bool", None),
        ("SYSTEM", "PAXChatter", "Passenger chatter", "bool", None),
    ]),
    ("Cockpit Lighting", [
        ("SYSTEM", "FloodLights", "Flood lights", "pct", None),
        ("SYSTEM", "PanelLights", "Panel lights", "pct", None),
        ("SYSTEM", "AnnLights", "Annunciators", "pct", None),
        ("SYSTEM", "CRTMaxLum", "CRT displays, max brightness", "pct", None),
        ("SYSTEM", "LCDMaxLum", "LCD displays, max brightness", "pct", None),
        ("SYSTEM", "LEDMaxLum", "LED displays, max brightness", "pct", None),
    ]),
    ("Ground and Units", [
        ("SYSTEM", "autoExtPwr", "Connect external power automatically", "bool", None),
        ("SYSTEM", "gsxSync", "Sync with GSX", "bool", None),
        ("SYSTEM", "Units", "Weight units", "choice", ["Pounds (lbs)", "Kilograms (kg)"]),
        ("SYSTEM", "AltArmAsFL", "Show armed altitude as flight level", "bool", None),
        ("SYSTEM", "SyncBaro", "Sync captain and first officer altimeters", "bool", None),
    ]),
]


def maddog_ini_path(community=None):
    return os.path.join(community or community_path(), MADDOG_PKG, "Data", "maddogx.ini")


def read_ini_values(path):
    """{(SECTION, key): value} from an ini, keeping the original text untouched."""
    vals, section = {}, ""
    for line in read_text(path).splitlines():
        t = line.strip()
        if t.startswith("[") and t.endswith("]"):
            section = t[1:-1].upper()
        elif "=" in t and not t.startswith(";"):
            k, v = t.split("=", 1)
            vals[(section, k.strip())] = v.strip()
    return vals


def write_ini_values(path, changes, backup_dir=None):
    """Change only the given (SECTION, key) values; keeps comments, order and CRLF line endings.
    The first time, a copy of the original is kept in backup_dir."""
    with open(path, "rb") as fh:
        raw = fh.read()
    if backup_dir:
        os.makedirs(backup_dir, exist_ok=True)
        keep = os.path.join(backup_dir, os.path.basename(path) + ".original")
        if not os.path.exists(keep):
            with open(keep, "wb") as fh:
                fh.write(raw)
    nl = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", "replace").split(nl)
    section, left = "", dict(changes)
    for i, line in enumerate(lines):
        t = line.strip()
        if t.startswith("[") and t.endswith("]"):
            section = t[1:-1].upper()
        elif "=" in t and not t.startswith(";"):
            k = t.split("=", 1)[0].strip()
            if (section, k) in left:
                lines[i] = re.match(r"[^=]*=[ \t]*", line).group() + left.pop((section, k))   # spacing stays
    if left:
        raise InstallError("settings not found in the file: " + ", ".join(k for _, k in left))
    write_atomic(path, nl.join(lines).encode("utf-8"))


def update_layout_files(pkg, rels):
    """Bring these files' entries in a package's layout.json up to date (MSFS checks size and
    date): changed files are refreshed, new files added, deleted files dropped."""
    lay_path = os.path.join(pkg, "layout.json")
    lay = read_json(lay_path)
    if not isinstance(lay, dict) or not isinstance(lay.get("content"), list):
        write_layout(pkg)
        return
    by_path = {e.get("path"): e for e in lay["content"]}
    for rel in rels:
        full = os.path.join(pkg, rel)
        if not os.path.isfile(full):
            if rel in by_path:
                lay["content"].remove(by_path.pop(rel))
            continue
        st = os.stat(full)
        e = by_path.get(rel)
        if e is None:
            e = {"path": rel}
            lay["content"].append(e)
            by_path[rel] = e
        e["size"] = st.st_size
        e["date"] = int((st.st_mtime + 11644473600) * 10_000_000)
    write_atomic(lay_path, json.dumps(lay, indent=2))


def update_layout_entry(pkg, rel):
    update_layout_files(pkg, [rel])


def save_maddog_settings(changes, community=None):
    community = community or community_path()
    path = maddog_ini_path(community)
    write_ini_values(path, changes, backup_dir=os.path.join(DATA_HOME, "backups"))
    update_layout_entry(os.path.join(community, MADDOG_PKG), "Data/maddogx.ini")


def human_size(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
