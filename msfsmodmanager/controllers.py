"""Measuring a joystick, yoke, throttle or pedals: live values, and tests with plain answers.

The Flatpak has no access to controllers, so a small read-only helper runs on the host (host access
the app already has) and prints what the kernel reports. Nothing is ever sent to a controller.
The tests say what was measured and what that may point to; they can't see inside a controller.
No GTK here.
"""
import json
import math
import os
import re
import statistics
import subprocess
import threading
import time
from dataclasses import dataclass, field

from . import core, installers

AXIS_NAMES = {0: "X", 1: "Y", 2: "Z", 3: "RX", 4: "RY", 5: "RZ", 6: "Throttle", 7: "Rudder", 8: "Wheel",
              9: "Gas", 10: "Brake", 40: "Extra"}
SPRING = (0, 1, 3, 4)                     # usually sticks and yokes, which return to the middle
PARTNER = {0: 1, 1: 0, 3: 4, 4: 3}        # the two directions of one stick

# Runs on the host: python3 -I -u -c HELPER list | stream <event id> <name>
HELPER = r'''
import array, fcntl, glob, json, os, select, struct, sys, time
def bits(d, what):
    try: words = open(d + "/device/capabilities/" + what).read().split()
    except OSError: return []
    size = struct.calcsize("l") * 8
    n = sum(int(w, 16) << (size * i) for i, w in enumerate(reversed(words)))
    return [i for i in range(n.bit_length()) if n >> i & 1]
def name(d):
    try: return " ".join(open(d + "/device/name", errors="replace").read().split())
    except OSError: return ""
def absinfo(fd, c):
    b = array.array("i", [0] * 6); fcntl.ioctl(fd, 0x80184540 + c, b); return list(b)
out = lambda o: print(json.dumps(o), flush=True)
if sys.argv[1] == "list":
    found = []
    for d in glob.glob("/sys/class/input/event*"):
        axes, keys = bits(d, "abs"), bits(d, "key")
        if glob.glob(d + "/device/js*") or (axes and any(0x120 <= k < 0x140 for k in keys)):
            i = os.path.basename(d)
            found.append({"id": i, "name": name(d), "axes": len([a for a in axes if not 16 <= a < 24]),
                          "buttons": len([k for k in keys if k >= 0x100]),
                          "ok": os.access("/dev/input/" + i, os.R_OK)})
    out(sorted(found, key=lambda f: (f["name"].lower(), int(f["id"][5:]))))
    sys.exit()
d = "/sys/class/input/" + os.path.basename(sys.argv[2])
if name(d) != sys.argv[3]: out({"error": "gone"}); sys.exit()
try: fd = os.open("/dev/input/" + os.path.basename(d), os.O_RDONLY | os.O_NONBLOCK)
except PermissionError: out({"error": "permission"}); sys.exit()
except OSError: out({"error": "gone"}); sys.exit()
info = {c: absinfo(fd, c) for c in bits(d, "abs")}
keys = [k for k in bits(d, "key") if k >= 0x100]
keys = [k for k in keys if k >= 0x120] + [k for k in keys if k < 0x120]    # as Linux numbers buttons
held = bytearray(96); fcntl.ioctl(fd, 0x80604518, held)                  # switches that are already on
t0 = time.time()
out({"axes": info, "keys": keys, "down": [k for k in keys if held[k // 8] >> k % 8 & 1]})
ev = struct.Struct("llHHi")
while True:
    ready = select.select([fd, 0], [], [], 5)[0]
    if 0 in ready and not os.read(0, 64): break          # the app closed
    if fd not in ready: continue
    try: data = os.read(fd, ev.size * 256)
    except BlockingIOError: continue
    except OSError: out({"error": "gone"}); break
    batch = []
    for i in range(0, len(data) - ev.size + 1, ev.size):
        s, u, ty, co, va = ev.unpack_from(data, i)
        t = round(s + u / 1e6 - t0, 4)
        if ty in (1, 3): batch.append([t, ty, co, va])
        elif ty == 0 and co == 3: batch += [[t, 3, c, absinfo(fd, c)[0]] for c in info]   # some were missed
    if batch: out(batch)
    time.sleep(0.01)
'''


class ControllerError(core.InstallError):
    pass


ERRORS = {"gone": "The controller was unplugged",
          "permission": "This system doesn't let apps read this controller. Unplug it and plug it in again; "
                        "if that doesn't help, it needs a udev rule (Steam's own controller rules often add it)",
          "python": "The check needs Python 3 on this system, and it wasn't found",
          "stopped": "Reading the controller stopped"}


def _command(*args):
    return installers.host_cmd(["python3", "-I", "-u", "-c", HELPER, *args])


def controllers():
    """[{id, name, axes, buttons, ok}] for what is plugged in."""
    try:
        r = subprocess.run(_command("list"), capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        got = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        got = None
    if not isinstance(got, list):
        raise ControllerError(ERRORS["python"])
    return got


@dataclass
class Recording:
    """What one controller did for a while. Axis values are % of the full range."""
    axes: list = field(default_factory=list)        # axis codes
    start: dict = field(default_factory=dict)       # {axis: % when it began}
    moves: dict = field(default_factory=dict)       # {axis: [(seconds, %)]}
    presses: list = field(default_factory=list)     # [(seconds, button number, down)]
    seconds: float = 0.0
    names: dict = field(default_factory=dict)       # the person's own: {axis: name, "b7": name of button 7}

    def name(self, axis):
        return axis_name(axis, self.names)

    def button(self, number):
        return button_name(number, self.names)

    def curve(self, axis, rate=100):
        """The axis's value at even steps in time: an axis only reports when it changes."""
        out, cur, todo, i = [], self.start[axis], self.moves.get(axis, []), 0
        for n in range(max(1, int(self.seconds * rate))):
            while i < len(todo) and todo[i][0] <= n / rate:
                cur = todo[i][1]
                i += 1
            out.append(cur)
        return out


def is_hat(code):
    return 16 <= code < 24


class Reader:
    """Follows one controller until close(). Safe to ask from another thread."""

    def __init__(self, controller, command=None):
        self.name = controller["name"]
        self.values, self.down, self.error = {}, set(), ""
        self.axes, self.keys, self.ready = {}, [], False
        self.lock = threading.Lock()
        self._rec, self._offset = None, None
        try:
            self.proc = subprocess.Popen(command or _command("stream", controller["id"], controller["name"]),
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError:
            raise ControllerError(ERRORS["python"])
        threading.Thread(target=self._follow, daemon=True).start()

    def percent(self, code, value):
        lo, hi = self.axes[code][1:3]
        return 100 * (value - lo) / ((hi - lo) or 1)

    def _follow(self):
        for line in self.proc.stdout:
            try:
                got = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                if isinstance(got, list):
                    for t, kind, code, value in got:
                        self._event(t, kind, code, value)
                elif "error" in got:
                    self.error = ERRORS.get(got["error"], ERRORS["stopped"])
                else:
                    self.axes = {int(c): v for c, v in got["axes"].items()}
                    self.keys = got["keys"]
                    self.down = {self.keys.index(k) + 1 for k in got.get("down", [])}
                    self.values = {c: self.percent(c, v[0]) for c, v in self.axes.items()}
                    self.ready = True
        code = self.proc.wait()
        with self.lock:
            self.error = self.error or (ERRORS["python"] if code == 127 else ERRORS["stopped"])

    def _event(self, t, kind, code, value):
        if kind == 3 and code in self.axes:
            value = self.percent(code, value)
            self.values[code] = value
            if self._rec:
                self._rec.moves.setdefault(code, []).append((self._at(t), value))
        elif kind == 1 and code in self.keys and value in (0, 1):
            number = self.keys.index(code) + 1
            (self.down.add if value else self.down.discard)(number)
            if self._rec:
                self._rec.presses.append((self._at(t), number, bool(value)))

    def _at(self, t):
        """The kernel's own time, counted from the start of the recording: exact even if we lag."""
        now = time.monotonic() - self._began
        if self._offset is None:
            self._offset = t - now
        return max(0.0, t - self._offset)

    def snapshot(self):
        with self.lock:
            return dict(self.values), set(self.down), self.error

    def record(self):
        with self.lock:
            axes = [c for c in self.axes if not is_hat(c)]
            self._began, self._offset = time.monotonic(), None
            self._rec = Recording(axes, {c: self.values[c] for c in axes})

    def stop(self):
        """The Recording since record()."""
        with self.lock:
            rec, self._rec = self._rec, None
            rec.seconds = time.monotonic() - self._began
            rec.moves = {c: m for c, m in rec.moves.items() if not is_hat(c)}
            return rec

    def close(self):
        try:
            self.proc.stdin.close()         # the helper ends by itself when this closes
        except OSError:
            pass
        try:
            self.proc.terminate()
        except OSError:
            pass


# ---------------------------------------------------------------- answers

@dataclass
class Finding:
    level: str          # "ok", "info", "warn" or "bad"
    title: str
    text: str


LEVELS = ("bad", "warn", "info", "ok")


def axis_name(code, names=None):
    """"Axis RY", or with a name of the person's own "Mini-stick up/down (RY)"."""
    short = AXIS_NAMES.get(code, str(code))
    return f"{names[code]} ({short})" if names and names.get(code) else f"Axis {short}"


def button_name(number, names=None):
    """"Button 7", or with a name of the person's own "Gear up (7)"."""
    mine = (names or {}).get(f"b{number}")
    return f"{mine} ({number})" if mine else f"Button {number}"


def _pct(v):
    v = round(v, 1)
    return f"{abs(v):.0f}%" if v == int(v) or v >= 10 else f"{v:.1f}%"


def _points(v):
    return f"{v:.1f} points"


def _part(values, p):
    s = sorted(values)
    return s[min(len(s) - 1, int(p * len(s)))]


def dead_zone(lo, hi):
    """The dead zone (% of the way from the middle to an end) that hides a rest between lo and hi,
    with a little to spare, or None if it would have to be too big to fly with."""
    need = 2 * max(abs(lo - 50), abs(hi - 50))
    zone = max(5, 5 * math.ceil((need + 2) / 5))
    return zone if zone <= 25 else None


def hands_off(rec):
    """Nobody touched it: where does each axis rest, and does it stay there?"""
    out = []
    for c in rec.axes:
        v = rec.curve(c)
        lo, hi, mid = _part(v, 0.01), _part(v, 0.99), statistics.median(v)
        quarter = max(1, len(v) // 4)
        wander = abs(statistics.median(v[-quarter:]) - statistics.median(v[:quarter]))
        spread = hi - lo
        at_end = mid < 5 or mid > 95
        stick = c in SPRING and not at_end
        off = abs(mid - 50)
        says, level = [f"Rests at {_pct(mid)}."], "ok"
        if at_end and c in SPRING:
            says.append("That is one of its ends, as a pedal or lever would.")
        elif not stick:
            says.append("A lever can rest anywhere.")
        elif off > 3:
            says.append("A stick that springs back should rest at about 50%.")
            level = "bad" if off > 12 else "warn"
        if wander > 1:
            says.append(f"It wandered by {_points(wander)} without being touched.")
            level = "bad" if wander > 5 or level == "bad" else "warn"
        if spread > 1.5:
            says.append(f"The reading flickers over {_points(spread)}, which often means a weak connection, "
                        "a worn sensor or electrical noise.")
            level = "bad" if spread > 8 or level == "bad" else "warn"
        elif spread > 0.5:
            says.append(f"It flickers by {_points(spread)}, which is small.")
        else:
            says.append("Steady.")
        if level != "ok" and stick:
            zone = dead_zone(lo, hi)
            says.append(f"A dead zone of about {zone}% in the sim would hide this." if zone else
                        "That is too much for a dead zone to hide.")
        out.append(Finding(level, rec.name(c), " ".join(says)))
    return sorted(out, key=lambda f: LEVELS.index(f.level))


def _spikes(v):
    """How often a value jumps away and comes straight back (within 0.15 s at 100 steps a second)."""
    half, n, inside = 8, 0, False
    for i in range(half, len(v) - half):
        away = abs(v[i] - statistics.median(v[i - half:i + half + 1])) > 4
        n += away and not inside
        inside = away
    return n


def _gaps(start, moves):
    """Stretches the reading skips at the same place more than once: [(from, to)]."""
    jumps, prev = [], start
    for _t, v in moves:
        if abs(v - prev) > 4:
            jumps.append((min(v, prev), max(v, prev)))
        prev = v
    out = []
    for a, b in jumps:
        same = [(x, y) for x, y in jumps if min(b, y) - max(a, x) > 0.6 * max(b - a, y - x)]
        if len(same) > 1 and not any(min(b, y) > max(a, x) for x, y in out):
            out.append((a, b))
    return out


def _follows(moved, other, bins=12):
    """(share of the other axis's movement explained by where the moved one is, its position when the
    other is furthest from where it began)."""
    groups = {}
    for m, o in zip(moved, other):
        groups.setdefault(min(bins - 1, max(0, int(m / 100 * bins))), []).append(o)
    mean = statistics.fmean(other)
    total = sum((o - mean) ** 2 for o in other)
    inside = sum(sum((o - statistics.fmean(g)) ** 2 for o in g) for g in groups.values())
    base = other[0]
    worst = max((b for b, g in groups.items() if len(g) >= 5), default=0,
                key=lambda b: abs(statistics.median(groups[b]) - base))
    return (1 - inside / total if total else 0), (100 * worst / bins, 100 * (worst + 1) / bins)


def one_control(rec):
    """One control was moved slowly from end to end: how well does it travel, and did anything else move?"""
    curves = {c: rec.curve(c) for c in rec.axes}
    travel = {c: max(v) - min(v) for c, v in curves.items()}
    moved = max(travel, key=travel.get, default=None)
    if moved is None or travel[moved] < 20:
        return [Finding("info", "Nothing moved far enough", "Move one control slowly from one end to the "
                        "other, twice, after the countdown.")]
    v = curves[moved]
    lo, hi = min(v), max(v)
    says, level = [f"Moved from {_pct(lo)} to {_pct(hi)}."], "ok"
    if lo > 2 or hi < 98:
        ends = " and ".join(e for e, miss in (("0%", lo > 2), ("100%", hi < 98)) if miss)
        says.append(f"It didn't reach {ends}. If you did move it all the way, calibrate it, or the sensor "
                    "isn't giving its full range.")
        level = "warn"
    else:
        says.append("It reaches both ends.")
    gaps = _gaps(rec.start[moved], rec.moves.get(moved, []))
    if gaps:
        says.append("It skips " + ", ".join(f"{_pct(a)} to {_pct(b)}" for a, b in gaps[:3]) +
                    " at the same place each time, which points to a worn spot in the sensor.")
        level = "bad"
    spikes = _spikes(v)
    if spikes:
        says.append(f"The reading jumped away and back {spikes} {'time' if spikes == 1 else 'times'}, which points "
                    "to a loose contact.")
        level = "bad"
    if not gaps and not spikes:
        says.append("No jumps or dropouts.")
    out = [Finding(level, f"{rec.name(moved)}, the one you moved", " ".join(says))]

    began = next((i for i, x in enumerate(v) if abs(x - v[0]) > 2), 0)
    quiet = []
    for c, o in curves.items():
        if c == moved:
            continue
        still = o[:max(1, began - 60)]              # up to just before the hand began to move
        base, noise = statistics.median(still), _part(still, 0.99) - _part(still, 0.01)
        lo, hi = _part(o[began:], 0.005), _part(o[began:], 0.995)
        change = max(hi - base, base - lo)
        if change <= max(2, 1.5 * noise + 1):
            if noise > 20:
                out.append(Finding("info", f"{rec.name(c)} was moved first", "This test is for one control at a "
                                   "time. Run it again for that one."))
            elif noise > 1.5:
                out.append(Finding("warn", f"{rec.name(c)} was already unsteady", f"It flickered over "
                                   f"{_points(noise)} before you moved anything. Hands Off looks at that."))
            else:
                quiet.append(rec.name(c).removeprefix("Axis "))
            continue
        share, (a, b) = _follows(v[began:], [base] + o[began + 1:])
        text = f"Went from {_pct(base)} at rest to between {_pct(lo)} and {_pct(hi)}, although you moved " \
               f"{rec.name(moved)}. "
        if PARTNER.get(moved) == c:
            out.append(Finding("info", f"{rec.name(c)} moved too", text + "It is the other direction of the same "
                               "stick, so your hand may have moved it."))
            continue
        text += (f"It follows the other control smoothly and is furthest off with that one at {a:.0f} to {b:.0f}%. "
                 "That points to wiring the two share, such as a weak ground or connector." if share > 0.7 else
                 "It jumped about without following the other control, which points to a loose contact.")
        out.append(Finding("bad" if change > 5 else "warn", f"{rec.name(c)} moved too",
                           text + " If you touched it by accident, run this again."))
    if quiet:
        out.append(Finding("ok", "The other axes stayed put", ", ".join(quiet)))
    pressed = sorted({n for _t, n, down in rec.presses if down})
    if pressed:
        out.append(Finding("info", "Buttons went off as well", ", ".join(map(rec.button, pressed)) +
                           ". Some levers press one at their ends; otherwise they shouldn't."))
    return out


BOUNCE = 0.06       # nobody lets go and presses again this fast


def buttons(rec):
    """Each button was pressed a few times: any that flicker, or count one press twice?"""
    seen, last_up, bounced = {}, {}, {}
    for t, n, down in rec.presses:
        if down:
            if n in last_up and t - last_up[n] < BOUNCE:
                bounced[n] = bounced.get(n, 0) + 1
            seen[n] = seen.get(n, 0) + 1
        else:
            last_up[n] = t
    if not seen:
        return [Finding("info", "No button was pressed", "Press each button once or twice after the countdown. "
                        "A hat switch isn't tested here: watch it in the live view.")]
    out = [Finding("bad", rec.button(n), f"Pressed itself again within {BOUNCE * 1000:.0f} thousandths of a second, "
                   f"{k} {'time' if k == 1 else 'times'}. The sim may see one press as two: the switch is worn or dirty.")
           for n, k in sorted(bounced.items())]
    good = [n for n in sorted(seen) if n not in bounced]
    if good:
        out.append(Finding("ok", f"{len(good)} {'button works' if len(good) == 1 else 'buttons work'}",
                           "; ".join(rec.button(n).removeprefix("Button ") + (f", {seen[n]}×" if seen[n] > 1 else "") for n in good)))
    return out


# key, name, seconds, what the person does, the analysis
TESTS = (
    ("rest", "Hands Off", 15, "Take your hands off the controller and don't touch the table.", hands_off),
    ("move", "Move One Control", 20, "Keep still for 3 seconds. Then move one lever, or one direction of a stick, "
     "slowly from end to end, twice. Leave everything else alone.", one_control),
    ("buttons", "Buttons", 20, "Press each button once or twice, at a normal speed.", buttons),
)


# ---------------------------------------------------------------- the person's own names for axes and buttons

MAX_NAME = 40


def _names_file():
    return os.path.join(core.DATA_HOME, "axis-names.json")


def clean_axis_name(text):
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())[:MAX_NAME].strip()


def clean_axis_names(got):
    """{controller: {axis code, or "b7" for button 7: name}}, only what is well-formed."""
    out = {}
    got = got.get("names") if isinstance(got, dict) else None
    for controller, axes in list(got.items())[:200] if isinstance(got, dict) else []:
        if 0 < len(controller) <= 300 and isinstance(axes, dict):
            good = {c if c[0] == "b" else int(c): clean_axis_name(n) for c, n in axes.items()
                    if re.fullmatch(r"[0-9]|[1-5][0-9]|6[0-3]|b[1-9][0-9]{0,2}", c)
                    and isinstance(n, str) and clean_axis_name(n)}
            if good:
                out[controller] = good
    return out


def all_axis_names():
    return clean_axis_names(core.read_json(_names_file()))


def axis_names(controller):
    return all_axis_names().get(controller, {})


def write_axis_names(names):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    core.write_atomic(_names_file(), json.dumps({"names": names}, indent=2, ensure_ascii=False))


def name_axis(controller, code, name):
    """Keep a name for one axis (or button, "b7") of a controller; empty goes back to the standard name."""
    names = all_axis_names()
    mine = {**names.get(controller, {}), code: clean_axis_name(name)}
    names[controller] = {c: n for c, n in sorted(mine.items(), key=lambda i: str(i[0])) if n}
    write_axis_names({k: v for k, v in names.items() if v})


# ---------------------------------------------------------------- saved results

MAX_RESULTS = 200


def _results_file():
    return os.path.join(core.DATA_HOME, "checkups.json")


def clean_results(got):
    def text(v, limit):
        return re.sub(r"[\x00-\x1f\x7f]", " ", v)[:limit] if isinstance(v, str) else ""
    out = []
    for r in got.get("results", []) if isinstance(got, dict) and isinstance(got.get("results"), list) else []:
        if not isinstance(r, dict) or not text(r.get("controller"), 300) or not isinstance(r.get("findings"), list):
            continue
        found = [{"level": f["level"], "title": text(f.get("title"), 200), "text": text(f.get("text"), 1500)}
                 for f in r["findings"][:200] if isinstance(f, dict) and f.get("level") in LEVELS]
        if found:
            out.append({"controller": text(r["controller"], 300), "test": text(r.get("test"), 60),
                        "when": text(r.get("when"), 40), "findings": found})
    return out[-MAX_RESULTS:]


def results(controller=None):
    """Saved results, newest first."""
    return [r for r in reversed(clean_results(core.read_json(_results_file())))
            if controller in (None, r["controller"])]


def _write(newest_first):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    core.write_atomic(_results_file(), json.dumps({"results": newest_first[::-1][-MAX_RESULTS:]}, indent=1,
                                                  ensure_ascii=False))


def make_result(controller, test, findings):
    return {"controller": controller, "test": test, "when": time.strftime("%Y-%m-%d %H:%M"),
            "findings": [{"level": f.level, "title": f.title, "text": f.text} for f in findings]}


def save_result(result):
    _write([result] + results())


def delete_result(result):
    left = results()
    if result in left:
        left.remove(result)
        _write(left)


def as_text(result):
    """For pasting into a message or a warranty claim."""
    mark = {"bad": "✘", "warn": "!", "info": "·", "ok": "✔"}
    return "\n".join([f"{result['controller']}: {result['test']}, {result['when']}"] +
                     [f"{mark[f['level']]} {f['title']}: {f['text']}" for f in result["findings"]])
