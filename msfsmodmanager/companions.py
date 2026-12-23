"""Side programs that MSFS starts with it (exe.xml), such as CabinSim, CrossCheck or an
aircraft's helper app.

MSFS reads exe.xml in its own settings folder (next to Packages) when it starts, and launches
every <Launch.Addon> that isn't disabled, inside its Proton prefix. Paths are Windows paths in
that prefix (C:\\users\\steamuser\\…). The app edits the list, and runs a program only when Launch is
pressed. Before its first change it keeps a copy of the sim's exe.xml in the app's data folder.

Linux programs (an AppImage, say) can't go in exe.xml, so they are kept in the app's own
settings. They start with Launch, or with the sim when it is started with Launch MSFS and the
program is switched to start with it.
"""
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import core, runlog

SKIP_DIRS = {"common files", "internet explorer", "windows media player", "windows nt", "windows defender",
             "windows mail", "windows photo viewer", "windows portable devices", "windows sidebar",
             "windowspowershell", "dotnet", "steam", "microsoft", "temp", "packages", "crashdumps",
             "microsoft.net", "reference assemblies", "msbuild"}
SKIP_EXE = re.compile(r"unins|setup|install|redist|runtime|vc_?redist|update|crash|helper|elevate|"
                      r"report|squirrel|dotnet|7z|launcher_?stub|generator", re.I)


@dataclass
class Program:
    name: str
    path: str            # Windows path
    disabled: bool
    args: str = ""
    found: bool = True   # the .exe is in the prefix
    linux = False

    @property
    def enabled(self):
        return not self.disabled


def settings_dir(community=None):
    community = community or core.community_path()
    return os.path.dirname(os.path.dirname(community.rstrip("/"))) if community else None


def exe_xml(community=None):
    d = settings_dir(community)
    return os.path.join(d, "exe.xml") if d else None


def drive_c(community=None):
    community = community or core.community_path()
    if community and "/drive_c/" in community:
        return community.split("/drive_c/")[0] + "/drive_c"
    return None


def to_linux(winpath, community=None):
    """C:\\users\\… → the file in the prefix (case-insensitive like Windows), or None."""
    c = drive_c(community)
    m = re.match(r"^[cC]:[\\/](.*)$", winpath.strip())
    if not c or not m:
        return None
    cur = c
    for part in [p for p in re.split(r"[\\/]+", m.group(1)) if p]:
        try:
            hit = next((e for e in os.listdir(cur) if e.lower() == part.lower()), None)
        except OSError:
            return None
        if hit is None:
            return None
        cur = os.path.join(cur, hit)
    return cur


def to_windows(path, community=None):
    c = drive_c(community)
    if not c or not os.path.abspath(path).startswith(c + os.sep):
        raise core.InstallError("pick a program inside the sim's Windows setup (its drive_c folder)")
    return "C:\\" + os.path.relpath(os.path.abspath(path), c).replace("/", "\\")


def _text(el, tag, default=""):
    child = el.find(tag)
    return (child.text or "").strip() if child is not None and child.text else default


ELECTRON_ARGS = "--no-sandbox --disable-gpu"


def default_args(linux_path):
    """Start options a Windows program is known to need under Proton: Electron apps (their
    folder has LICENSE.electron.txt) usually open no window without these."""
    electron = os.path.isfile(os.path.join(os.path.dirname(linux_path), "LICENSE.electron.txt"))
    return ELECTRON_ARGS if electron else ""


@dataclass
class LinuxProgram:
    name: str
    path: str
    found: bool = True
    with_msfs: bool = False
    args = ""
    linux = True
    enabled = True


DOC_PATH = re.compile(r"^/run/(?:user/\d+|flatpak)/doc/([^/]+)/")


def host_path(path):
    """The real path of a file picked in the sandbox's file chooser. For folders the Flatpak has
    no permission for, the chooser returns a stand-in under /run/user/…/doc/ that mustn't be kept."""
    m = DOC_PATH.match(path)
    if not m:
        return path
    try:
        real = os.getxattr(path, "user.document-portal.host-path")
    except OSError:
        real = _portal_host_path(m.group(1))
    real = os.fsdecode(real or b"").rstrip("\0")
    if not real or DOC_PATH.match(real):
        raise core.InstallError("the program's real location couldn't be found; "
                                "put it in your Downloads folder and choose it there")
    return real


def _portal_host_path(doc_id):
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        out = bus.call_sync("org.freedesktop.portal.Documents", "/org/freedesktop/portal/documents",
                            "org.freedesktop.portal.Documents", "GetHostPaths",
                            GLib.Variant("(as)", ([doc_id],)), None, Gio.DBusCallFlags.NONE, 5000, None)
        return bytes(out.unpack()[0].get(doc_id, b""))
    except Exception:  # no PyGObject, or a portal too old for GetHostPaths
        return b""


def _host_test(flag, path):
    """`test -f/-x path` on the real system: the sandbox can't see most of it."""
    from . import installers
    if not installers.sandboxed():
        return os.path.isfile(path) and (flag != "-x" or os.access(path, os.X_OK))
    try:
        return all(subprocess.run(installers.host_cmd(["test", f, path]), capture_output=True,
                                  timeout=10).returncode == 0 for f in {"-f", flag})
    except (OSError, subprocess.TimeoutExpired):
        return False


def _linux_entries():
    got = core.load_settings().get("linux_programs")
    return [e for e in got if isinstance(e, dict) and e.get("path")] if isinstance(got, list) else []


def linux_programs():
    return [LinuxProgram(e.get("name") or os.path.basename(e["path"]), e["path"], _host_test("-f", e["path"]),
                         e.get("with_msfs") is True)
            for e in _linux_entries()]


def add_linux(path, name=""):
    path = os.path.abspath(host_path(path))
    if path.lower().endswith(".exe"):
        raise core.InstallError("that's a Windows program: use Choose a Windows Program…")
    if not _host_test("-x", path):
        raise core.InstallError("that file isn't a program. Allow it to run as a program in its "
                                "file properties, then add it again")
    entries = _linux_entries()
    if any(e["path"] == path for e in entries):
        raise core.InstallError("that program is already in the list")
    if not name.strip():
        name = re.sub(r"[-_.](x86_64|amd64)$", "",
                      re.sub(r"\.appimage$", "", os.path.basename(path), flags=re.I), flags=re.I)
    core.save_settings(linux_programs=entries + [{"name": name.strip(), "path": path}])
    return name.strip()


def remove_linux(path):
    core.save_settings(linux_programs=[e for e in _linux_entries() if e["path"] != path] or None)


def set_with_msfs(path, on):
    core.save_settings(linux_programs=[dict(e, with_msfs=bool(on)) if e["path"] == path else e
                                       for e in _linux_entries()])


def is_running(prog):
    """True if a Linux program is running on the real system, run directly or by a shell or
    Python (an AppImage keeps a process under its own path)."""
    from . import installers
    path = re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", prog.path)
    pattern = rf"^([^ ]*(sh|python[0-9.]*) )?{path}( |$)"
    try:
        return subprocess.run(installers.host_cmd(["pgrep", "-f", "--", pattern]),
                              capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def read(community=None):
    path = exe_xml(community)
    if not path or not os.path.isfile(path):
        return []
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        raise core.InstallError("the sim's exe.xml couldn't be read (it isn't valid XML)")
    out = []
    for a in root.iter("Launch.Addon"):
        p = Program(_text(a, "Name") or "(no name)", _text(a, "Path"),
                    _text(a, "Disabled", "False").lower() == "true", _text(a, "CommandLine"))
        p.found = to_linux(p.path, community) is not None
        out.append(p)
    return out


def _load(community):
    path = exe_xml(community)
    if path and os.path.isfile(path):
        try:
            return ET.parse(path).getroot()
        except ET.ParseError:
            raise core.InstallError("the sim's exe.xml couldn't be read (it isn't valid XML)")
    root = ET.Element("SimBase.Document", {"Type": "Launch", "version": "1,0"})
    for tag, text in (("Descr", "Launch"), ("Filename", "exe.xml"), ("Disabled", "False"),
                      ("Launch.ManualLoad", "False")):
        ET.SubElement(root, tag).text = text
    return root


def _save(root, community):
    path = exe_xml(community)
    if not path:
        raise core.InstallError("the sim's settings folder wasn't found")
    keep = os.path.join(core.DATA_HOME, "backups")
    if os.path.isfile(path) and not os.path.exists(os.path.join(keep, "exe.xml.original")):
        os.makedirs(keep, exist_ok=True)
        shutil.copy2(path, os.path.join(keep, "exe.xml.original"))
    if os.path.isfile(path):
        os.makedirs(keep, exist_ok=True)
        shutil.copy2(path, os.path.join(keep, "exe.xml.previous"))
    ET.indent(root, "  ")
    body = ET.tostring(root, encoding="unicode")
    data = ('<?xml version="1.0" encoding="Windows-1252"?>\r\n' + body.replace("\n", "\r\n") + "\r\n")
    tmp = path + ".mlm-tmp"
    with open(tmp, "wb") as fh:
        fh.write(data.encode("cp1252", "xmlcharrefreplace"))
    os.replace(tmp, path)


def _addons(root):
    return list(root.iter("Launch.Addon"))


def set_enabled(index, enabled, community=None):
    root = _load(community)
    a = _addons(root)[index]
    d = a.find("Disabled")
    if d is None:
        d = ET.SubElement(a, "Disabled")
    d.text = "False" if enabled else "True"
    _save(root, community)


def remove(index, community=None):
    root = _load(community)
    a = _addons(root)[index]
    for parent in root.iter():
        if a in list(parent):
            parent.remove(a)
            break
    _save(root, community)


def set_args(index, args, community=None):
    root = _load(community)
    a = _addons(root)[index]
    el = a.find("CommandLine")
    if args.strip():
        if el is None:
            el = ET.SubElement(a, "CommandLine")
        el.text = args.strip()
    elif el is not None:
        a.remove(el)
    _save(root, community)


def add(name, linux_path, args="", community=None, enabled=True):
    win = to_windows(linux_path, community)
    if not win.lower().endswith(".exe"):
        raise core.InstallError("pick a program (.exe)")
    root = _load(community)
    if any(_text(a, "Path").lower() == win.lower() for a in _addons(root)):
        raise core.InstallError("that program is already in the list")
    a = ET.SubElement(root, "Launch.Addon")
    ET.SubElement(a, "Name").text = name.strip() or os.path.splitext(os.path.basename(linux_path))[0]
    ET.SubElement(a, "Disabled").text = "False" if enabled else "True"
    ET.SubElement(a, "Path").text = win
    if args.strip():
        ET.SubElement(a, "CommandLine").text = args.strip()
    _save(root, community)
    return win


def suggestions(community=None, limit=40):
    """Programs installed in the sim's Windows setup that could be side programs: [(name, path)].
    Leaves out installers, uninstallers, runtimes and Windows' own programs."""
    c = drive_c(community)
    if not c:
        return []
    have = {p.path.lower() for p in read(community)} if exe_xml(community) else set()
    roots = [os.path.join(c, "Program Files"), os.path.join(c, "Program Files (x86)")]
    user = os.path.join(c, "users", "steamuser")
    roots += [os.path.join(user, "AppData", "Local", "Programs"), os.path.join(user, "AppData", "Local"),
              os.path.join(user, "AppData", "Roaming")]
    out, seen = [], set()
    for r in roots:
        if not os.path.isdir(r):
            continue
        base_depth = r.rstrip("/").count("/")
        for d, dirs, files in os.walk(r):
            depth = d.count("/") - base_depth
            dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS and not x.startswith(".")
                       and not (d == r and x.lower() == "programs" and r.endswith("Local"))
                       and x.lower() != "microsoft flight simulator 2024"]
            if depth >= 4:
                dirs[:] = []
            for f in files:
                if not f.lower().endswith(".exe") or SKIP_EXE.search(f):
                    continue
                full = os.path.join(d, f)
                win = to_windows(full, community)
                if win.lower() in have or full in seen:
                    continue
                seen.add(full)
                out.append((os.path.splitext(f)[0], full))
    out.sort(key=lambda t: t[0].lower())
    return out[:limit]




# Start a program beside the running sim. Sharing the prefix isn't enough to see MSFS: protontricks'
# Flatpak has its own /tmp, so it starts a second Windows session, and a program in another container
# than the sim's Wine server can't read process details (some then fail while starting). So enter the
# sim's own container, as its user, with the sim's environment, less what belongs to that one process.
# $1: the sim's process; $2: the program; the rest: its arguments.
JOIN_SIM = r"""
pid=$1 exe=$2; shift 2
fail() { echo "$1. Switch it on in Side Programs instead: MSFS then starts it the next time." >&2; exit 1; }
wine=$(readlink "/proc/$pid/exe") || fail "The running sim couldn't be read"
wine=${wine%%/lib*/wine/*}/bin/wine
vars=()
while IFS= read -r -d '' v; do
  case $v in
    WINESERVERSOCKET=*|WINEPRELOADRESERVE=*|WINELOADER*=*|WINEDATADIR=*|WINEBUILDDIR=*) ;;
    [A-Za-z_]*=*) vars+=("$v") ;;
  esac
done < "/proc/$pid/environ"
enter=(nsenter -t "$pid" -U -m --preserve-credentials)
"${enter[@]}" test -x "$wine" || fail "The program couldn't be started beside the running sim"
exec "${enter[@]}" env -i "${vars[@]}" sh -c 'cd "$1" && shift && exec "$@"' sh "${exe%/*}" "$wine" "$exe" "$@"
"""


def sim_pid():
    """The running sim's process number on the real system, or ''."""
    from . import installers
    try:
        r = subprocess.run(installers.host_cmd(["pgrep", "-o", "-f", "--",
                                                r'^"?[A-Za-z]:.*[\\/]FlightSimulator2024\.exe']),
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    pid = r.stdout.strip()
    return pid if r.returncode == 0 and pid.isdigit() else ""


def launch_command(prog, community=None, how=None, sim=""):
    """The command that starts a side program in the sim's Proton prefix (as MSFS would). sim is the
    running sim's process number: the program then joins its Windows session."""
    from . import installers
    exe = to_linux(prog.path, community)
    if not exe:
        raise core.InstallError(f"{prog.path} wasn't found in the sim's Windows setup")
    prefix = os.path.dirname(drive_c(community))
    # --watch-bus would end the program when the app closes; a side program should outlive it
    if sim:
        cmd = installers.host_cmd(["bash", "-c", JOIN_SIM, "mlm-join", sim, exe], os.path.dirname(exe))
    else:
        cmd = installers.command(exe, prefix, how)
    cmd = [a for a in cmd if a != "--watch-bus"]
    if prog.args:
        # split like Windows: spaces separate, quotes group, backslashes are plain characters
        cmd += [a.replace('"', "") for a in re.findall(r'(?:[^\s"]|"[^"]*"?)+', prog.args)]
    return cmd, os.path.dirname(exe)


def linux_command(prog):
    """The command that starts a Linux program on the real system, so that it outlives the app."""
    from . import installers
    folder = os.path.dirname(prog.path)
    cmd = [a for a in installers.host_cmd([prog.path], cwd=folder) if a != "--watch-bus"]
    return cmd, folder if not installers.sandboxed() else None


def launch(prog, community=None):
    """Start a side program now, without waiting for it. MSFS can be running or not."""
    if prog.linux:
        if not _host_test("-x", prog.path):
            raise core.InstallError(f"{prog.path} wasn't found, or isn't allowed to run as a program")
        cmd, cwd = linux_command(prog)
    else:
        cmd, cwd = launch_command(prog, community, sim=sim_pid())
    return runlog.start(cmd, cwd=cwd)
