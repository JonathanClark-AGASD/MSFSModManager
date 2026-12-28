"""Notice that MSFS was updated, or that an update is waiting. Only reads: the version inside the sim's
program file and Steam's record of the install. No GTK here.

What was seen last is kept apart from the settings and isn't backed up: it's about this PC's sim."""
import json
import os
import re
import struct
import time
from dataclasses import dataclass

from . import core, history

EXE = "FlightSimulator2024.exe"
_known = {}         # {(path, size, mtime): version}: the file is only read again after it changed


@dataclass
class Status:
    version: str = ""           # "1.9.37.0", "" if it can't be read
    date: str = ""              # when that version arrived
    waiting: bool = False       # Steam has an update to install
    before: str = ""            # the version before an update the person hasn't dealt with yet
    told: bool = False          # the banner about it was used


def exe_version(path):
    """The version in a Windows program's resources, e.g. "1.9.37.0", or ""."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8192)
            pe = struct.unpack_from("<I", head, 60)[0]
            if head[:2] != b"MZ" or head[pe:pe + 4] != b"PE\0\0":
                return ""
            sections, optional = struct.unpack_from("<H", head, pe + 6)[0], struct.unpack_from("<H", head, pe + 20)[0]
            for i in range(sections):
                at = pe + 24 + optional + 40 * i
                if head[at:at + 8].rstrip(b"\0") == b".rsrc":
                    size, start = struct.unpack_from("<II", head, at + 16)
                    fh.seek(start)
                    data = fh.read(min(size, 32 << 20))
                    fixed = data.find(struct.pack("<I", 0xFEEF04BD))        # VS_FIXEDFILEINFO
                    if fixed < 0:
                        return ""
                    minor, major, patch, build = struct.unpack_from("<HHHH", data, fixed + 8)
                    return f"{major}.{minor}.{build}.{patch}"
    except (OSError, struct.error):
        pass
    return ""


def _install():
    """(the sim's program file, Steam's record of it as text), or None."""
    for lib in core.steam_libraries():
        text = core.read_text(os.path.join(lib, "steamapps", f"appmanifest_{core.STEAM_APPID}.acf"))
        m = re.search(r'"installdir"\s+"([^"/\\]+)"', text)
        if m and m.group(1) not in (".", ".."):
            return os.path.join(lib, "steamapps", "common", m.group(1), EXE), text
    return None


def _waiting(text):
    got = {k.lower(): int(v) for k, v in re.findall(r'"(StateFlags|buildid|TargetBuildID)"\s+"(\d+)"', text, re.I)}
    return bool(got.get("stateflags", 0) & 2) or got.get("targetbuildid", 0) not in (0, got.get("buildid", 0))


def _file():
    return os.path.join(core.DATA_HOME, "sim-version.json")


def _seen():
    got = core.read_json(_file())
    got = got if isinstance(got, dict) else {}
    return {k: got[k] for k in ("version", "before") if isinstance(got.get(k), str)} | {"told": got.get("told") is True}


def _write(**seen):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    core.write_atomic(_file(), json.dumps(seen))


def status():
    """Look at the sim now, and remember its version. The first time there is nothing to compare with."""
    found = _install()
    if not found:
        return Status()
    path, record = found
    try:
        st = os.stat(path)
    except OSError:
        return Status(waiting=_waiting(record))
    mark = (path, st.st_size, st.st_mtime_ns)
    if mark not in _known:
        _known[mark] = exe_version(path)
    out = Status(_known[mark], time.strftime("%Y-%m-%d", time.localtime(st.st_mtime)), _waiting(record))
    seen = _seen()
    if out.version and out.version != seen.get("version"):
        # several updates in a row still count from the last version that was dealt with
        seen = {"version": out.version, "before": seen.get("before") or seen.get("version", ""), "told": False}
        if seen["before"] == out.version:
            seen["before"] = ""                     # an update was taken back
        try:
            was = _seen().get("version")
            _write(**seen)
            if was:
                history.sim_updated(was, out.version, min(int(st.st_mtime), int(time.time())))
        except OSError:
            pass
    out.before, out.told = seen.get("before", ""), seen["told"]
    return out


def told():
    """The person followed the banner: it goes, the Troubleshooting tab still shows the update."""
    seen = _seen()
    _write(**{**seen, "told": True})


def dealt_with():
    seen = _seen()
    if seen.get("before"):
        _write(version=seen.get("version", ""), before="", told=False)
