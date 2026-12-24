"""Start MSFS 2024 through Steam, then the Linux side programs switched to start with it.

Windows side programs are in exe.xml and the sim starts those itself, so they are never
started from here.
"""
import time

from . import companions, core, installers, runlog

STEAM_URI = f"steam://rungameid/{core.STEAM_APPID}"
TIMEOUT = 600   # seconds: Steam may have to start, update or prepare shaders first


def steam_command():
    """Hand the sim's steam:// link to the real system, so whichever Steam (native or Flatpak)
    handles those links starts it."""
    return [a for a in installers.host_cmd(["xdg-open", STEAM_URI]) if a != "--watch-bus"]


def open_steam():
    return runlog.start(steam_command())


def begin(profile=None, community=None):
    """Switch to `profile` if given, then ask Steam to start the sim. Returns (Launch, what
    apply_profile returned or None). If the profile can't be applied, the sim isn't started."""
    if core.sim_running():
        raise core.InstallError("it's already running")
    result = core.apply_profile(profile, community) if profile else None
    return Launch(open_steam()), result


class Launch:
    """A sim start that is under way: call tick() every few seconds until it stops waiting."""

    def __init__(self, proc, timeout=TIMEOUT, clock=time.monotonic):
        self.proc, self.clock = proc, clock
        self.deadline = clock() + timeout
        self.vr = self.lost_headset = False     # set by the window for a VR start
        self.programs = []        # [(name, Popen)] started once the sim ran, to watch for failures

    def tick(self):
        """(state, started, failed): state is "waiting", "running", "failed" (the link couldn't
        be opened) or "timeout". started and failed describe side programs, once running."""
        if core.sim_running():
            return ("running", *start_side_programs(self.programs))
        if self.proc.poll() not in (None, 0):
            return "failed", [], []
        return ("timeout" if self.clock() >= self.deadline else "waiting"), [], []


def start_side_programs(procs=None):
    """Start the Linux programs switched to start with MSFS that aren't running yet.
    Returns (names started, ["name: why it failed"])."""
    started, failed = [], []
    for prog in companions.linux_programs():
        if not prog.with_msfs or companions.is_running(prog):
            continue
        try:
            proc = companions.launch(prog)
            started.append(prog.name)
            if procs is not None:
                procs.append((prog.name, proc))
        except (core.InstallError, OSError) as e:
            failed.append(f"{prog.name}: {e}")
    return started, failed
