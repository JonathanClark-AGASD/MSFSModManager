"""The sim's control layouts: read, explain, compare, copy, and keep notes about them.

MSFS 2024 keeps each layout as XML text in Steam's cloud folder, userdata/<id>/2537590/remote/. This
module only ever reads there. <id> is the user's Steam account number: never show it. Notes live in
the app's own data. No GTK here.
"""
import json
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field

from . import core

MAX_LAYOUT = 4 << 20
COPY_EXT = ".msfscontrols"
COPY_FORMAT = 1
MAX_COPY_FILES = 500
MAX_NOTE = 1000

# ---------------------------------------------------------------- plain words

_WORDS = {"DEC": "decrease", "DECR": "decrease", "INC": "increase", "INCR": "increase", "DN": "down",
          "ELEV": "elevator", "ALT": "altitude", "HDG": "heading", "VS": "vertical speed", "SPD": "speed",
          "THROTTLE1": "throttle 1", "THROTTLE2": "throttle 2", "THROTTLE3": "throttle 3",
          "THROTTLE4": "throttle 4", "MIXTURE1": "mixture 1", "MIXTURE2": "mixture 2",
          "AP": "autopilot", "ATHR": "autothrottle", "PROP": "propeller", "ENG": "engine",
          "ANTISKID": "anti-skid", "FULL": "full", "BRAKES": "brakes", "RWY": "runway"}
_KEEP = {"ATC", "VOR", "ADF", "NAV", "COM", "DME", "GPS", "APU", "EFB", "VR", "TCAS", "ILS", "FLC", "TOGA",
         "GPWS", "ELT", "MFD", "PFD", "G1000", "UI", "XPNDR", "OBS", "RPM", "ATT", "FD", "POV", "3RD"}


def plain_action(name):
    """KEY_ELEV_TRIM_DN → "Elevator trim down"."""
    s = re.sub(r"^KEY_", "", name)
    s = re.sub(r"^AXIS_(.+?)(?:_SET)?(?:_EX\d+)?$", r"\1_AXIS", s)
    s = re.sub(r"_AXIS_SET(?:_EX\d+)?$", "_AXIS", s)
    words = [w if w in _KEEP else _WORDS.get(w, w.lower()) for w in s.split("_") if w]
    text = " ".join(words)
    return text[:1].upper() + text[1:] if text else name


_VK = {8: "Backspace", 9: "Tab", 13: "Enter", 19: "Pause", 20: "Caps Lock", 27: "Esc", 32: "Space",
       33: "Page Up", 34: "Page Down", 35: "End", 36: "Home", 45: "Insert", 46: "Delete",
       106: "Numpad *", 107: "Numpad +", 109: "Numpad -", 110: "Numpad .", 111: "Numpad /",
       160: "Shift", 161: "Right Shift", 162: "Ctrl", 163: "Right Ctrl", 164: "Alt", 165: "Right Alt",
       **{96 + n: f"Numpad {n}" for n in range(10)}}


def plain_input(info, code):
    """One <KEY> as a person would say it: "Button 7", "Hat up", "R-Axis Y", "Ctrl"."""
    info = " ".join(info.split())
    m = re.match(r"Joystick\s*Button (\d+)$", info)
    if m:
        return f"Button {m[1]}"
    m = re.match(r"Joystick\s*Pov (\w+)$", info)
    if m:
        return "Hat " + m[1].replace("_", " ").lower()
    m = re.match(r"Joystick\s*(.+)$", info)
    if m:
        return m[1]
    if code in _VK:
        return _VK[code]
    if info:
        return info.upper() if len(info) == 1 else info.replace("_", " ")
    return f"Key {code}"


def _rank(name):
    """Levers first, then the hat, then buttons in number order, then keys."""
    group = (0 if re.search(r"Axis|Slider", name) else 1 if name.startswith("Hat ") else
             2 if name.startswith("Button ") else 3)
    return group, [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def is_axis(name):
    return bool(re.search(r"Axis|Slider", name)) and not re.search(r"[+-]$", name)


# ---------------------------------------------------------------- one layout

_AXIS_SETTINGS = (("AxisDeadZone", "dead zone"), ("AxisOutDeadZone", "outer dead zone"),
                  ("AxisSensitivy", "sensitivity +"), ("AxisSensitivyMinus", "sensitivity -"),   # sic
                  ("AxisNeutral", "neutral"), ("AxisResponseRate", "reactivity"))


@dataclass
class Layout:
    file: str
    name: str
    device: str
    kind: str                                       # "General", "Airplanes", …
    bindings: dict = field(default_factory=dict)    # {"Button 7": ["Aileron trim left", …]}
    raw: dict = field(default_factory=dict)         # {"Aileron trim left": "KEY_AILERON_TRIM_LEFT"}
    axes: dict = field(default_factory=dict)        # {"X": {"dead zone": 5}} where not the default
    actions: int = 0
    data: bytes = b""

    @property
    def summary(self):
        lever = sum(is_axis(b) for b in self.bindings)
        rest = len(self.bindings) - lever
        what = "key" if self.device == "Keyboard" else "button"
        bits = [f"{n} {w if n == 1 else p}" for n, w, p in (
            (lever, "axis", "axes"), (rest, what, what + "s")) if n]
        return ", ".join(bits) + f", {self.actions} {'action' if self.actions == 1 else 'actions'} set" \
            if bits else "nothing set"

    @property
    def text(self):
        """Everything the search looks at."""
        return " ".join([self.name, self.device, self.kind, *self.bindings, *self.raw, *self.raw.values()]).lower()


def _number(v):
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return 0


def parse(data, file=""):
    """A Layout from a layout file's bytes, or None if it isn't one."""
    if len(data) > MAX_LAYOUT or b"<FriendlyName" not in data[:4096] or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return None
    text = re.sub(r"<\?xml[^>]*\?>", "", data.decode("utf-8-sig", "replace"), count=1)
    try:
        root = ET.fromstring(f"<Layout>{text}</Layout>")        # the file has no single root of its own
    except ET.ParseError:
        return None
    name, dev = root.find("FriendlyName"), root.find("Device")
    if name is None or dev is None:
        return None
    cat = dev.find("AircraftInfo")
    cat = cat.get("CategoryName", "") if cat is not None else ""
    kind = {"": "General", "AIRPLANE": "Airplanes", "HELICOPTER": "Helicopters"}.get(
        cat, cat.replace("_", " ").capitalize())
    lay = Layout(file, " ".join((name.text or "").split()) or "Unnamed layout",
                 " ".join(dev.get("DeviceName", "").split()) or "Unknown controller", kind, data=data)
    for ax in dev.iterfind("Axes/Axis"):
        got = {label: _number(ax.get(key)) for key, label in _AXIS_SETTINGS
               if _number(ax.get(key)) != (-1 if key == "AxisResponseRate" else 0)}
        if got:
            lay.axes[ax.get("AxisName", "?")] = got
    seen = {}
    for ctx in dev.iterfind("Context"):
        for act in ctx.iterfind("Action"):
            for slot in ("Primary", "Secondary"):
                for keys in act.iterfind(slot):
                    combo = " + ".join(plain_input(k.get("Information", ""), int(k.text) if
                                                   (k.text or "").strip().isdigit() else -1)
                                       for k in keys.iterfind("KEY"))
                    raw = act.get("ActionName", "")
                    if combo and raw:
                        # the same action can sit in several of the sim's situations: listed once
                        seen.setdefault(combo, {})[plain_action(raw)] = raw
    for combo in sorted(seen, key=_rank):
        lay.bindings[combo] = sorted(seen[combo])
        lay.raw.update(seen[combo])
    lay.actions = len(lay.raw)
    return lay


def folder():
    """The cloud folder with the layouts: the one used last, if several people use this Steam."""
    found = []
    for root in core.steam_roots():
        users = os.path.join(root, "userdata")
        for user in os.listdir(users) if os.path.isdir(users) else ():
            d = os.path.join(users, user, core.STEAM_APPID, "remote")
            try:
                newest = max((e.stat().st_mtime for e in os.scandir(d) if e.is_file()), default=0)
            except OSError:
                continue
            if newest:
                found.append((newest, d))
    return max(found)[1] if found else None


_cache = {}


def layouts(where=None):
    """Every layout in the sim's folder, by controller, then name."""
    where = where or folder()
    out = []
    for e in sorted(os.scandir(where), key=lambda e: e.name) if where and os.path.isdir(where) else ():
        try:
            st = e.stat()
            if not e.is_file() or st.st_size > MAX_LAYOUT:
                continue
            key = (st.st_mtime_ns, st.st_size)
            if _cache.get(e.path, (None,))[0] != key:
                with open(e.path, "rb") as fh:
                    _cache[e.path] = key, parse(fh.read(MAX_LAYOUT + 1), e.name)
        except OSError:
            continue
        if _cache[e.path][1]:
            out.append(_cache[e.path][1])
    return sorted(out, key=_order)


def _order(lay):
    return lay.device == "Keyboard", lay.device.lower(), lay.name.lower(), lay.kind


# ---------------------------------------------------------------- comparing

def compare(a, b):
    """What differs: [(input, what it does in a, what it does in b)], levers first; axis settings last."""
    out = [(k, a.bindings.get(k, []), b.bindings.get(k, []))
           for k in sorted(set(a.bindings) | set(b.bindings), key=_rank)
           if a.bindings.get(k) != b.bindings.get(k)]
    for ax in sorted(set(a.axes) | set(b.axes)):
        x, y = a.axes.get(ax, {}), b.axes.get(ax, {})
        if x != y:
            out.append((f"{ax} settings", *([f"{k} {v:g}" for k, v in s.items()] or ["standard"] for s in (x, y))))
    return out


# ---------------------------------------------------------------- notes

def _notes_file():
    return os.path.join(core.DATA_HOME, "control-notes.json")


def clean_notes(got):
    """Only well-formed notes; used for the app's own file and for ones out of a backup."""
    out = []
    for n in got.get("notes", []) if isinstance(got, dict) and isinstance(got.get("notes"), list) else []:
        if not isinstance(n, dict) or not all(isinstance(n.get(k), str) and 0 < len(n[k]) <= 300
                                              for k in ("file", "name", "device", "kind")):
            continue
        note = n.get("note") if isinstance(n.get("note"), str) else ""
        planes = n.get("aircraft") if isinstance(n.get("aircraft"), list) else []
        planes = list(dict.fromkeys(p for p in planes if isinstance(p, str) and 0 < len(p) <= 300))[:200]
        note = clean_note(note)
        if note or planes:
            out.append({k: n[k] for k in ("file", "name", "device", "kind")} | {"note": note, "aircraft": planes})
    return out[:1000]


def clean_note(text):
    return re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", text).strip()[:MAX_NOTE]


def load_notes():
    return clean_notes(core.read_json(_notes_file()))


def save_notes(notes):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    core.write_atomic(_notes_file(), json.dumps({"notes": notes}, indent=2, ensure_ascii=False))


def _same(n, lay):
    return (n["device"], n["name"], n["kind"]) == (lay.device, lay.name, lay.kind)


def match_notes(found, notes):
    """({layout file: note}, [notes without a layout]).

    The sim can give a re-imported layout a new file name, so a note whose file is gone moves to the one
    layout with the same controller, name and kind. If that isn't clear, the person decides."""
    by_file = {lay.file: lay for lay in found}
    got, lost = {}, []
    for n in notes:
        lay = by_file.get(n["file"])
        if lay and lay.device == n["device"]:
            got[n["file"]] = n
        else:
            lost.append(n)
    still = []
    for n in lost:
        fits = [lay for lay in found if _same(n, lay) and lay.file not in got]
        rivals = [m for m in lost if _same_note(m, n)]
        if len(fits) == 1 and len(rivals) == 1:
            got[fits[0].file] = n
        else:
            still.append(n)
    return got, still


def _same_note(a, b):
    return all(a[k] == b[k] for k in ("device", "name", "kind"))


def set_note(lay, note, aircraft, replacing=None):
    """Write the note for one layout (empty and no aircraft: remove it). replacing: the old note."""
    notes = [n for n in load_notes() if n != replacing and n["file"] != lay.file]
    notes += clean_notes({"notes": [{"file": lay.file, "name": lay.name, "device": lay.device, "kind": lay.kind,
                                     "note": note, "aircraft": list(aircraft)}]})
    save_notes(notes)


def forget_note(note):
    save_notes([n for n in load_notes() if n != note])


# ---------------------------------------------------------------- a copy of every layout

@dataclass
class Copy:
    created: str
    layouts: list
    notes: list


def save_copy(dest, found=None):
    """Write every layout, byte for byte, and the notes to one file. Returns how many layouts."""
    found = layouts() if found is None else found
    if not found:
        raise core.InstallError("no control layouts were found")
    tmp = dest + ".mlm-tmp"
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps({
                "format": COPY_FORMAT, "app": "MSFS 24 Mod Manager", "created": time.strftime("%Y-%m-%d %H:%M"),
                "notes": load_notes()}, indent=1, ensure_ascii=False))
            for lay in found:
                z.writestr(f"layouts/{lay.file}", lay.data)
        open_copy(tmp)                              # a copy that can't be read back is no use
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return len(found)


def open_copy(path):
    """A checked Copy. Nothing in it is ever written to the sim."""
    bad = core.InstallError("this isn't a copy of control layouts made by MSFS 24 Mod Manager")
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > MAX_COPY_FILES or any(i.file_size > MAX_LAYOUT or i.flag_bits & 1 for i in infos):
                raise bad
            m = json.loads(z.read("manifest.json"))
            if not isinstance(m, dict) or type(m.get("format")) is not int:
                raise bad
            if m["format"] > COPY_FORMAT:
                raise core.InstallError("this copy was made by a newer version of the app")
            found = [parse(z.read(i), i.filename[8:]) for i in infos
                     if re.fullmatch(r"layouts/[^/\\]+", i.filename)]
    except (OSError, KeyError, ValueError, RuntimeError, RecursionError, NotImplementedError, EOFError,
            zipfile.BadZipFile, zipfile.zlib.error):
        raise bad
    if not any(found):
        raise bad
    created = m.get("created") if isinstance(m.get("created"), str) else ""
    return Copy(created[:40], sorted((x for x in found if x), key=_order), clean_notes(m))


def compare_copy(copy, now):
    """[(state, old layout, layout now)]: "changed", "gone", "new" or "same", in that order."""
    out, used = [], set()
    by_file = {lay.file: lay for lay in now}
    for old in copy.layouts:
        cur = by_file.get(old.file)
        if cur is None or cur.device != old.device:
            fits = [x for x in now if (x.device, x.name, x.kind) == (old.device, old.name, old.kind)
                    and x.file not in used and not any(o.file == x.file for o in copy.layouts)]
            cur = fits[0] if len(fits) == 1 else None
        if cur is None:
            out.append(("gone", old, None))
            continue
        used.add(cur.file)
        out.append(("changed" if compare(old, cur) or old.name != cur.name else "same", old, cur))
    out += [("new", None, lay) for lay in now if lay.file not in used]
    order = ("changed", "gone", "new", "same")
    return sorted(out, key=lambda r: order.index(r[0]))
