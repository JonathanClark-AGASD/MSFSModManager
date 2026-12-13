"""Which airports a scenery package provides, and duplicate airports (scenery conflicts).

Read-only. The reliable source is the package's compiled scenery: every airport an add-on adds or
replaces is an airport record in a BGL file under `scenery/`. BGL layout used here (public format,
checked against real MSFS 2020 and MSFS 2024 packages):

- header (0x38 bytes): bytes 01 02 92 19, number of sections at 0x14; section table follows at 0x38,
  20 bytes each: type, size flag, number of subsections, offset, total size. Type 0x03 = airports.
- airport subsection entries are 16 or 20 bytes (``((flag & 0x10000) | 0x40000) >> 14``); the last
  three numbers are record count, offset and size.
- airport record: WORD id, DWORD size, then fixed fields. The ICAO is a packed DWORD (38 symbols:
  space, 0-9, A-Z): at 0x28 shifted by 5 in the classic record (id 0x3C FSX, 0x56 MSFS 2020 SDK),
  at 0x4C shifted by 6 in the MSFS 2024 SDK record (id 0x113). Subrecords follow the fixed part;
  id 0x19 holds the airport's name.

Fallback, only for packages with no BGL files at all (MSFS Store packages keep theirs inside
encrypted .fsarchive files): the ICAO from the package name (`publisher-airport-ICAO-…`) or an
ICAO-shaped word in the title ("KPIT Pittsburgh International Airport").

Results are cached by package path + modification times, in memory and in
`<cache>/airports.json`.
"""
import json
import os
import re
import struct
from dataclasses import dataclass, field

from . import core

AIRPORT_SECTION = 0x03
# record id -> (offset of the packed ICAO, shift, end of the fixed part where subrecords start)
AIRPORT_RECORDS = {0x3C: (0x28, 5, 0x38), 0x56: (0x28, 5, 0x44), 0x113: (0x4C, 6, 0x5C)}
NAME_SUBRECORD = 0x19
CACHE_FILE = os.path.join(core.CACHE_HOME, "airports.json")
_CACHE_VERSION = 1
_ICAO_RE = re.compile(r"^(?=.*[A-Z])[A-Z0-9]{3,5}$")
# words that look like an ICAO code in titles and folder names but aren't
_NOT_ICAO = {"PACK", "MEGA", "FREE", "MSFS", "FS20", "FS24", "LITE", "PLUS", "DEMO", "FULL", "BETA", "ORBX",
             "FSDT", "NEXT", "PART", "FREEWARE", "TEST", "MODS", "MESH", "LOD", "HD", "UHD", "SDK", "GSX",
             "AI", "VDGS", "FIX", "PATCH", "CITY", "PARK", "BASE", "LAKE", "PORT", "FIELD", "INTL", "WEST",
             "EAST", "NORTH", "SOUTH", "SKY", "AERO", "AIRPORT", "MOD", "V1", "V2", "V3", "2020", "2024"}
_ICAO_FIRST = set("ABCDEFGHKLMNOPRSTUVWYZ")   # ICAO region letters (no I, J, Q, X)


def _decode_ident(value):
    out = ""
    while value:
        value, c = divmod(value, 38)
        out = (" " if c == 0 else "?" if c == 1 else chr(48 + c - 2) if c < 12 else chr(65 + c - 12)) + out
    return out.strip()


def encode_ident(icao):
    """Packed ICAO as stored in a BGL (before shifting). For tests."""
    v = 0
    for ch in icao.upper():
        v = v * 38 + (0 if ch == " " else ord(ch) - 48 + 2 if ch.isdigit() else ord(ch) - 65 + 12)
    return v


def _read_name(rec, start):
    """The airport name from the 0x19 subrecord, looking at the first few subrecords only."""
    p = start
    for _ in range(12):
        if p + 6 > len(rec):
            return ""
        sid, size = struct.unpack_from("<HI", rec, p)
        if size < 6:
            return ""
        if sid == NAME_SUBRECORD:
            raw = rec[p + 6:p + size].split(b"\0", 1)[0]
            return raw.decode("utf-8", "replace").strip()
        p += size
    return ""


def bgl_airports(path):
    """{ICAO: airport name} for the airport records in one BGL file ({} if none or unreadable)."""
    found = {}
    try:
        with open(path, "rb") as f:
            head = f.read(0x38)
            if len(head) < 0x38 or head[:4] != b"\x01\x02\x92\x19":
                return found
            header_size, = struct.unpack_from("<I", head, 4)
            nsec, = struct.unpack_from("<I", head, 0x14)
            if not 0 < nsec < 1000 or not 0x38 <= header_size < 0x1000:
                return found
            f.seek(header_size)
            table = f.read(20 * nsec)
            for i in range(len(table) // 20):
                stype, flag, nsub, off, _total = struct.unpack_from("<5I", table, 20 * i)
                if stype != AIRPORT_SECTION or not 0 < nsub < 100000:
                    continue
                esz = ((flag & 0x10000) | 0x40000) >> 14
                f.seek(off)
                subs = f.read(nsub * esz)
                for j in range(len(subs) // esz):
                    nrec, roff, rsize = struct.unpack_from("<3I", subs, j * esz + esz - 12)
                    pos, end = roff, roff + rsize
                    for _ in range(min(nrec, 10000)):
                        if pos + 6 > end:
                            break
                        f.seek(pos)
                        rec = f.read(0x200)
                        if len(rec) < 6:
                            break
                        rid, size = struct.unpack_from("<HI", rec, 0)
                        if size < 6:
                            break
                        layout = AIRPORT_RECORDS.get(rid)
                        if layout and len(rec) >= layout[0] + 4:
                            ident = _decode_ident(struct.unpack_from("<I", rec, layout[0])[0] >> layout[1])
                            if _ICAO_RE.match(ident):
                                name = _read_name(rec[:size], layout[2])
                                if name or ident not in found:
                                    found[ident] = name
                        pos += size
    except (OSError, struct.error):
        pass
    return found


def _bgl_files(pkg):
    scenery = core._ci(pkg, "scenery")
    if not scenery:
        return []
    out = []
    for d, _dirs, files in os.walk(scenery):
        out += [os.path.join(d, f) for f in files if f.lower().endswith(".bgl")]
    return sorted(out)


def icao_from_names(name, title="", content_type=""):
    """ICAO codes guessed from a package's folder name and title (fallback, see the module doc)."""
    found = []
    parts = [s for s in re.split(r"[-_ .]+", name.upper()) if s]
    for i, s in enumerate(parts[:-1]):
        if s in ("AIRPORT", "AIRPORTS") and _looks_icao(parts[i + 1]):
            found.append(parts[i + 1])
    sceneryish = content_type.upper() in ("SCENERY", "AIRPORT") or "airport" in (name + " " + title).lower()
    if sceneryish:
        for w in re.findall(r"\b[A-Z][A-Z0-9]{3}\b", title):     # written in capitals in the title
            if _looks_icao(w):
                found.append(w)
    return list(dict.fromkeys(found))


def _looks_icao(w):
    return len(w) == 4 and w[0] in _ICAO_FIRST and _ICAO_RE.match(w) and w not in _NOT_ICAO


# ---------------------------------------------------------------- cache

_cache = None
_dirty = False


def _load_cache():
    global _cache
    if _cache is None:
        data = core.read_json(CACHE_FILE)
        ok = isinstance(data, dict) and data.get("version") == _CACHE_VERSION
        _cache = data.get("packages", {}) if ok and isinstance(data.get("packages"), dict) else {}
    return _cache


def save_cache():
    global _dirty
    if not _dirty or _cache is None:
        return
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": _CACHE_VERSION, "packages": _cache}, f)
        os.replace(tmp, CACHE_FILE)
        _dirty = False
    except OSError:
        pass


def _stamp(pkg):
    out = []
    for p in (pkg, os.path.join(pkg, "layout.json"), os.path.join(pkg, "manifest.json"),
              core._ci(pkg, "scenery") or ""):
        try:
            out.append(round(os.path.getmtime(p), 3))
        except OSError:
            out.append(0)
    return out


def package_airports(pkg, title="", content_type="", name=None):
    """{ICAO: airport name ("" if unknown)} for one package folder. Cached by path + mtimes."""
    global _dirty
    cache = _load_cache()
    stamp = _stamp(pkg)
    hit = cache.get(pkg)
    if isinstance(hit, dict) and hit.get("stamp") == stamp and isinstance(hit.get("airports"), dict):
        return dict(hit["airports"])
    bgls = _bgl_files(pkg)
    airports = {}
    for b in bgls:
        for icao, nm in bgl_airports(b).items():
            if nm or icao not in airports:
                airports[icao] = nm
    if not bgls:
        airports = {i: "" for i in icao_from_names(name or os.path.basename(pkg.rstrip("/")), title, content_type)}
    cache[pkg] = {"stamp": stamp, "airports": airports}
    _dirty = True
    return dict(airports)


def store_item_airports(item):
    """{ICAO: name} for an MSFS Store item: from its downloaded package, else from its id."""
    if getattr(item, "path", ""):
        return package_airports(item.path, item.name, item.content_type, item.id)
    return {i: "" for i in icao_from_names(item.id, "", item.content_type)}


# ---------------------------------------------------------------- conflicts

@dataclass
class Conflict:
    icao: str
    name: str = ""                                   # the airport's name, when a package has it
    packages: list = field(default_factory=list)     # enabled Community / Community2024 Packages
    store: list = field(default_factory=list)        # enabled MSFS Store items (store.StoreItem)


SKIP_CATEGORIES = {"Aircraft", "Liveries"}


def find_conflicts(packages, store_items=()):
    """Airports provided by two or more enabled Community add-ons, or by an enabled Community add-on
    and an enabled MSFS Store item. The sim's own airports aren't looked at. Sorted by ICAO."""
    by_icao = {}
    for p in packages:
        if not p.enabled or p.category in SKIP_CATEGORIES:
            continue
        for icao, nm in package_airports(p.path, p.title, p.content_type, p.name).items():
            c = by_icao.setdefault(icao, Conflict(icao))
            c.packages.append(p)
            c.name = c.name or nm
    for it in store_items:
        if not it.enabled:
            continue
        for icao, nm in store_item_airports(it).items():
            c = by_icao.get(icao)
            if c is not None:
                c.store.append(it)
                c.name = c.name or nm
    save_cache()
    return [c for _, c in sorted(by_icao.items())
            if len(c.packages) >= 2 or (c.packages and c.store)]


def conflicts_by_path(conflicts):
    """{package path: [Conflict, …]} for marking rows."""
    out = {}
    for c in conflicts:
        for p in c.packages:
            out.setdefault(p.path, []).append(c)
    return out
