"""Throttle stops of FlyByWire-based Airbuses (A32NX and aircraft built on it).

Each keeps ONE calibration, ThrottleConfiguration.ini in its WASM work folder, read when the aircraft
loads: for every engine a low and high lever position (-1..1) per stop. What the aircraft doesn't check:
a stop without width is skipped (full reverse then snaps back to idle), and stops must not overlap.
The app only ever changes the known values in an existing file, with the sim closed, and keeps named
calibrations so each throttle can have its own. No GTK here."""
import glob
import json
import os
import re
import time
from dataclasses import dataclass, field

from . import core

STOPS = [("reverse", "Full reverse"), ("reverse_idle", "Reverse idle"), ("idle", "Idle"), ("climb", "Climb"),
         ("flex_mct", "Flex / MCT"), ("toga", "TO GA")]
LABEL = dict(STOPS)
KEYS = [f"{s}_{end}" for s, _ in STOPS for end in ("low", "high")]
COMMON = ("reverse_on_axis", "toga_on_axis")
FILE = "ThrottleConfiguration.ini"
AIRCRAFT = {"flybywire-aircraft-a320-neo": "FlyByWire A32NX", "flybywire-aircraft-a380-842": "FlyByWire A380X",
            "headwindsim-aircraft-a330-900": "Headwind A330-900"}
HALF = 0.05         # half a stop's width: the aircraft's own default
APART = 0.02        # always left free between two stops
CLOSEST = 0.06      # stops nearer than this can't be told apart
STEADY = 1.0        # points a lever may wander while a stop is being set
MAX_SAVED, MAX_NAME = 50, 60


class ThrottleError(core.InstallError):
    pass


@dataclass
class Setup:
    """The calibration in one aircraft's file."""
    package: str
    path: str
    values: dict = field(default_factory=dict)      # {"reverse_on_axis": bool, "toga_on_axis": bool, "axes": {"1": {key: float}}}
    when: str = ""

    @property
    def name(self):
        return AIRCRAFT.get(self.package, self.package)

    @property
    def engines(self):
        return sorted(self.values["axes"], key=int)


def roaming():
    if os.environ.get("MLM_ROAMING"):               # testing: a scratch copy instead of the real sim
        return os.environ["MLM_ROAMING"]
    pfx = core.find_prefix()
    return pfx and os.path.join(pfx, core.ROAMING_REL)


def _read(path):
    """(values, {(section, wanted key): key as spelled in the file}) or None if it isn't such a file."""
    try:
        if os.path.getsize(path) > 100_000:
            return None
        raw = core.read_ini_values(path)
    except OSError:
        return None
    spelled = {(sec, k.lower()): k for sec, k in raw}
    low = {(sec, k.lower()): v for (sec, k), v in raw.items()}
    axes = {}
    for sec in {s for s, _ in low}:
        m = re.fullmatch(r"THROTTLE_AXIS_([1-9])", sec)
        if m:
            axes[m.group(1)] = {k: low.get((sec, k)) for k in KEYS}
    values = clean_values({**{k: low.get(("THROTTLE_COMMON", k), "").lower() in ("true", "1") for k in COMMON},
                           "axes": axes})
    return values and (values, spelled)


def setups():
    base, out = roaming(), []
    if not base:
        return out
    for path in sorted(glob.glob(os.path.join(glob.escape(base), "WASM", "*", "*", "work", FILE))):
        got = _read(path)
        if got:
            out.append(Setup(os.path.basename(os.path.dirname(os.path.dirname(path))), path, got[0],
                             time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))))
    return out


def clean_values(got):
    """The calibration if it is complete and well-formed, else None."""
    if not isinstance(got, dict) or not isinstance(got.get("axes"), dict) or not 1 <= len(got["axes"]) <= 4:
        return None
    axes = {}
    for n, axis in got["axes"].items():
        if not re.fullmatch("[1-9]", str(n)) or not isinstance(axis, dict):
            return None
        try:
            axes[str(n)] = {k: round(float(axis[k]), 6) for k in KEYS}
        except (KeyError, TypeError, ValueError):
            return None
        if not all(-1.5 <= v <= 1.5 for v in axes[str(n)].values()):     # also catches nan
            return None
    return {**{k: bool(got.get(k)) for k in COMMON}, "axes": axes}


def used_stops(values):
    """The stops the levers have: reverse and TO GA can be left to buttons."""
    return [s for s, _ in STOPS if (values["reverse_on_axis"] or not s.startswith("reverse"))
            and (values["toga_on_axis"] or s != "toga")]


def problems(values):
    """What would make the aircraft miss a stop, in plain words."""
    out = []
    for n in sorted(values["axes"], key=int):
        axis, before = values["axes"][n], None
        for s in used_stops(values):
            lo, hi = axis[s + "_low"], axis[s + "_high"]
            if hi <= lo:
                out.append(f"Engine {n}: {LABEL[s]} has no width, so the aircraft can miss it")
            elif before and lo <= axis[before + "_high"]:
                out.append(f"Engine {n}: {LABEL[before]} and {LABEL[s]} overlap")
            before = s
    return out


# ---------------------------------------------------------------- setting the stops

def steady(samples):
    """The middle of some readings in percent, or None if the lever was moving."""
    v = sorted(samples)
    return v[len(v) // 2] if v and v[-1] - v[0] <= STEADY else None


def ranges(points, reverse=True):
    """{key: value} for one engine from its lever's readings, {stop: percent of travel}. Works either way round."""
    order = [s for s, _ in STOPS if s in points]
    at = [points[s] / 50 - 1 for s in order]
    if at[-1] < at[0]:
        at = [-v for v in at]                       # the sim's Reverse Axis turns it round
    gaps = [b - a for a, b in zip(at, at[1:])]
    for i, gap in enumerate(gaps):
        if gap < CLOSEST:
            a, b = LABEL[order[i]], LABEL[order[i + 1]]
            raise ThrottleError(f"{a} and {b} are too close together" if gap > -CLOSEST else
                                f"{b} should be further forward than {a}")
    out = {}
    for i, (s, v) in enumerate(zip(order, at)):
        half = min([HALF] + [(g - APART) / 2 for g in gaps[max(0, i - 1):i + 1]])
        lo, hi = v - half, v + half
        if i == 0 and (reverse or v < -0.8):
            lo = -1.0                               # the end of the travel, even if the lever stops short of it
        if i == len(order) - 1 and v > 0.8:
            hi = 1.0
        out[s + "_low"], out[s + "_high"] = round(max(-1.0, lo), 6), round(min(1.0, hi), 6)
    return out


def calibration(old, taken, reverse):
    """New values from {stop: {engine: percent}}; what the levers don't have keeps its old value."""
    new = {**old, "reverse_on_axis": reverse, "axes": {}}
    for n, axis in sorted(old["axes"].items()):
        try:
            new["axes"][n] = {**axis, **ranges({s: taken[s][n] for s in used_stops(new)}, reverse)}
        except ThrottleError as e:
            raise ThrottleError(f"Engine {n}: {e}")
    return new


def where(values, engine, percent, backwards=False):
    """Which stop a lever is in, or which two it is between."""
    v = (percent / 50 - 1) * (-1 if backwards else 1)
    axis, before = values["axes"][engine], None
    for s in used_stops(values):
        if v < axis[s + "_low"]:
            return f"between {LABEL[before]} and {LABEL[s]}" if before else f"below {LABEL[s]}"
        if v <= axis[s + "_high"]:
            return LABEL[s]
        before = s
    return f"beyond {LABEL[before]}"


def write(setup, values):
    """Put a calibration into the aircraft's file. The one there before is kept among the saved ones."""
    if core.sim_running():
        raise ThrottleError("Close MSFS first. The aircraft only reads its stops when it loads")
    got = _read(setup.path)
    if not got:
        raise ThrottleError("The aircraft's calibration file can't be read any more")
    now, spelled = got
    if set(now["axes"]) != set(values["axes"]):
        raise ThrottleError(f"This one is for {len(values['axes'])} engines, the aircraft has {len(now['axes'])}")
    if bad := problems(values):
        raise ThrottleError(bad[0])
    changes = {}
    for k in COMMON:
        if now[k] != values[k]:
            if ("THROTTLE_COMMON", k) not in spelled:
                raise ThrottleError("The aircraft's calibration file has changed its format")
            changes[("THROTTLE_COMMON", spelled[("THROTTLE_COMMON", k)])] = str(values[k]).lower()
    for n, axis in values["axes"].items():
        sec = f"THROTTLE_AXIS_{n}"
        changes.update({(sec, spelled[(sec, k)]): f"{v:.6f}" for k, v in axis.items() if now["axes"][n][k] != v})
    if not changes:
        return
    if not any(s["values"] == now for s in saved(setup.package)):
        keep(setup.package, f"Before {time.strftime('%Y-%m-%d %H:%M')}", now)
    core.write_ini_values(setup.path, changes)


# ---------------------------------------------------------------- saved calibrations, one per throttle

def _saved_file():
    return os.path.join(core.DATA_HOME, "throttle-stops.json")


def clean_name(text):
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())[:MAX_NAME].strip()


def clean_saved(got):
    got = got.get("saved") if isinstance(got, dict) else None
    out = []
    for s in got[:MAX_SAVED] if isinstance(got, list) else []:
        if not isinstance(s, dict) or not all(isinstance(s.get(k), str) for k in ("package", "name", "when")):
            continue
        values = clean_values(s.get("values"))
        if values and clean_name(s["name"]) and re.fullmatch(r"[\w .+-]{1,120}", s["package"]):
            out.append({"package": s["package"], "name": clean_name(s["name"]), "when": s["when"][:16],
                        "values": values})
    return out


def saved(package=None):
    return [s for s in clean_saved(core.read_json(_saved_file())) if package in (None, s["package"])]


def write_saved(newest_first):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    core.write_atomic(_saved_file(), json.dumps({"saved": newest_first[:MAX_SAVED]}, indent=1, ensure_ascii=False))


def keep(package, name, values):
    """Save under a name; one with the same name for the same aircraft is replaced."""
    new = {"package": package, "name": clean_name(name) or "Unnamed", "when": time.strftime("%Y-%m-%d %H:%M"),
           "values": values}
    write_saved([new] + [s for s in saved() if (s["package"], s["name"]) != (package, new["name"])])


def forget(entry):
    write_saved([s for s in saved() if s != entry])


def for_backup():
    """The saved ones, and what the aircraft use now if that isn't among them."""
    out = saved()
    for s in setups():
        if not any(o["package"] == s.package and o["values"] == s.values for o in out):
            out.insert(0, {"package": s.package, "name": f"In use {s.when}", "when": s.when, "values": s.values})
    return out[:MAX_SAVED]
