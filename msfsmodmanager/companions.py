"""Side programs that MSFS starts with it (exe.xml), such as CabinSim, CrossCheck or an
aircraft's helper app.

MSFS reads exe.xml in its own settings folder (next to Packages) when it starts, and launches
every <Launch.Addon> that isn't disabled, inside its Proton prefix. Paths are Windows paths in
that prefix (C:\\users\\steamuser\\…). The app only edits the list: it never runs these itself.
Before its first change it keeps a copy of the sim's exe.xml in the app's data folder.
"""
import os
import re
import shlex
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from . import core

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


def add(name, linux_path, args="", community=None):
    win = to_windows(linux_path, community)
    if not win.lower().endswith(".exe"):
        raise core.InstallError("pick a program (.exe)")
    root = _load(community)
    if any(_text(a, "Path").lower() == win.lower() for a in _addons(root)):
        raise core.InstallError("that program is already in the list")
    a = ET.SubElement(root, "Launch.Addon")
    ET.SubElement(a, "Name").text = name.strip() or os.path.splitext(os.path.basename(linux_path))[0]
    ET.SubElement(a, "Disabled").text = "False"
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




def launch_command(prog, community=None, how=None):
    """The command that starts a side program in the sim's Proton prefix (as MSFS would)."""
    from . import installers
    exe = to_linux(prog.path, community)
    if not exe:
        raise core.InstallError(f"{prog.path} wasn't found in the sim's Windows setup")
    prefix = os.path.dirname(drive_c(community))
    # --watch-bus would end the program when the app closes; a side program should outlive it
    cmd = [a for a in installers.command(exe, prefix, how) if a != "--watch-bus"]
    if prog.args:
        cmd += shlex.split(prog.args, posix=False)
    return cmd, os.path.dirname(exe)


def launch(prog, community=None):
    """Start a side program now, without waiting for it. MSFS can be running or not."""
    cmd, cwd = launch_command(prog, community)
    return subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
