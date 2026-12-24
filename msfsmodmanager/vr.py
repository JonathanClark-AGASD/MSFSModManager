"""Start MSFS 2024 in VR in the order that works: WiVRn, then the headset, then the sim.

WiVRn puts its OpenXR runtime file in place when a headset connects, and Steam hands that file to
the sim only while the sim starts. A sim started before the headset connected can't switch to VR
until it is restarted, so nothing here starts it early. No GTK in this module.
"""
import os
import re
import subprocess

from . import core, installers, runlog

WIVRN_ID = "io.github.wivrn.wivrn"
OPTION = "PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES=1"     # Steam hides the runtime from games without it

# Prints one of STATES. --auto-start=no: looking must never start WiVRn.
_STATUS = """
pgrep -x vrserver >/dev/null && { echo steamvr; exit; }
v=$(busctl --user --auto-start=no --timeout=4 get-property io.github.wivrn.Server \
    /io/github/wivrn/Server io.github.wivrn.Server HeadsetConnected 2>/dev/null) || { echo off; exit; }
[ "$v" = "b true" ] || { echo waiting; exit; }
grep -qi wivrn "${XDG_CONFIG_HOME:-$HOME/.config}/openxr/1/active_runtime.json" 2>/dev/null || {
    echo no-runtime; exit; }
echo ready
"""
STATES = ("steamvr", "off", "waiting", "no-runtime", "ready")


def status():
    """"off" (WiVRn isn't running), "waiting" (no headset yet), "no-runtime" (headset connected, but
    games can't find WiVRn), "steamvr" (SteamVR is open, which gets in WiVRn's way) or "ready"."""
    try:
        r = subprocess.run(installers.host_cmd(["sh", "-c", _STATUS]), capture_output=True, text=True,
                           timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return "off"
    out = r.stdout.strip()
    return out if out in STATES else "off"


def wivrn_command():
    """How to open WiVRn on this system, or None if it isn't installed."""
    if installers._host_flatpak_has(WIVRN_ID):
        return ["flatpak", "run", WIVRN_ID]
    native = installers._host_has("wivrn-dashboard")
    return [native] if native else None


def open_wivrn():
    cmd = wivrn_command()
    if not cmd:
        raise core.InstallError("WiVRn isn't installed")
    # without --watch-bus, so WiVRn stays open when this app is closed
    return runlog.start([a for a in installers.host_cmd(cmd) if a != "--watch-bus"])


def launch_options(text):
    """MSFS 2024's launch options in the text of a Steam localconfig.vdf ("" if it has none)."""
    keys, last = [], ""
    for line in text.splitlines():
        line = line.strip()
        if line == "{":
            keys.append(last)
        elif line == "}":
            keys = keys[:-1]
        else:
            parts = re.findall(r'"((?:\\.|[^"\\])*)"', line)
            last = parts[0] if parts else ""
            if len(parts) == 2 and last == "LaunchOptions" and keys[-1:] == [core.STEAM_APPID]:
                return re.sub(r"\\(.)", r"\1", parts[1])
    return ""


def option_set():
    """Do MSFS's launch options let it see WiVRn? None if Steam's settings can't be read. Steam saves
    them a little late, so a False is worth a warning, not a refusal."""
    found = None
    for root in core.steam_roots():
        users = os.path.join(root, "userdata")
        for user in os.listdir(users) if os.path.isdir(users) else ():
            text = core.read_text(os.path.join(users, user, "config", "localconfig.vdf"))
            if text:
                if OPTION in launch_options(text).split():
                    return True
                found = False
    return found


class Preflight:
    """The wait before a VR start: call tick() every couple of seconds until it says "ready"."""

    def __init__(self):
        self.proc = None        # WiVRn, if it was opened from here
        self._ready = 0

    def tick(self):
        """One of STATES, or "failed" if WiVRn closed with an error. Opens WiVRn once if it's off.
        "ready" has to hold twice in a row, so a headset that drops straight away doesn't count."""
        state = status()
        if state != "ready":
            self._ready = 0
        else:
            self._ready += 1
            if self._ready < 2:
                return "waiting"
        if state == "off":
            if self.proc is None:
                self.proc = open_wivrn()
            elif self.proc.poll() not in (None, 0):
                return "failed"
        return state
