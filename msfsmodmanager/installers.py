"""Run Windows add-on installers (.exe/.msi) inside MSFS 2024's own Proton prefix.

Many add-ons (Navigraph, FSUIPC, PMDG, Orbx, …) only ship as Windows installers. Run in the
sim's prefix, they install where the sim expects, exactly as on Windows. Only ever run a
program the user picked on purpose; the downloads the app installs itself still refuse programs.
"""
import os
import re
import shlex
import shutil
import subprocess
import zipfile

from . import core

INSTALLER_EXT = (".exe", ".msi")
STAGING_REL = "drive_c/users/steamuser/Downloads/MSFS Mod Manager"


def sandboxed():
    return os.path.exists("/.flatpak-info")


# Programs started through flatpak-spawn --host may get no DISPLAY and so on, and then can't open a
# window (or, for xdg-open, find the desktop). Take those from the user's systemd session, which
# the desktop fills in at login; anything already set, and systems without systemd, are left alone.
DESKTOP_ENV = """
for v in $(systemctl --user show-environment 2>/dev/null | grep -E \
  '^(DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|XDG_CURRENT_DESKTOP|XDG_SESSION_TYPE|DESKTOP_SESSION|KDE_FULL_SESSION|KDE_SESSION_VERSION)=[A-Za-z0-9_./:@+-]*$'); do
  n=${v%%=*}
  eval "[ -n \\"\\${$n}\\" ]" || export "$v"
done
exec "$@"
"""


def host_cmd(argv, cwd=None):
    """argv as run on the real system (through flatpak-spawn when inside the Flatpak). The host
    can't see the sandbox's own folders, so it always gets a real working folder."""
    if sandboxed():
        return ["flatpak-spawn", "--host", "--watch-bus",
                f"--directory={cwd or os.path.expanduser('~')}",
                "sh", "-c", DESKTOP_ENV, "sh"] + argv
    return argv


def _host_has(cmd):
    try:
        r = subprocess.run(host_cmd(["sh", "-c", f"command -v {shlex.quote(cmd)}"]),
                           capture_output=True, text=True, timeout=10)
        return r.returncode == 0 and r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _host_flatpak_has(app_id):
    try:
        r = subprocess.run(host_cmd(["flatpak", "info", app_id]), capture_output=True, timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def compat_tool_name(steam_root):
    """The Proton build Steam uses for MSFS 2024 (its own setting, else the global default)."""
    text = core.read_text(os.path.join(steam_root, "config", "config.vdf"))
    i = text.find('"CompatToolMapping"')
    if i < 0:
        return ""
    seg = text[i:]
    for key in (core.STEAM_APPID, "0"):
        m = re.search(r'"%s"\s*\{\s*"name"\s*"([^"]*)"' % key, seg)
        if m and m.group(1):
            return m.group(1)
    return ""


def proton_path(steam_root=None):
    """Path to the `proton` script MSFS runs with, or ''."""
    roots = [steam_root] if steam_root else core.steam_roots()
    for root in roots:
        name = compat_tool_name(root) or "proton_experimental"
        cands = []
        if name == "proton_experimental":
            cands.append("Proton - Experimental")
        elif name == "proton_hotfix":
            cands.append("Proton Hotfix")
        elif m := re.match(r"proton_(\d+)$", name):
            cands.append(f"Proton {m.group(1)}.0")
        for lib in core.steam_libraries():
            for c in cands:
                p = os.path.join(lib, "steamapps", "common", c, "proton")
                if os.path.isfile(p):
                    return p
        p = os.path.join(root, "compatibilitytools.d", name, "proton")
        if os.path.isfile(p):
            return p
    return ""


def runner():
    """How installers will be started: ('protontricks', path) / ('protontricks-flatpak', id) /
    ('proton', path) / ('', reason)."""
    if path := _host_has("protontricks-launch"):
        return "protontricks", path
    if _host_flatpak_has("com.github.Matoking.protontricks"):
        return "protontricks-flatpak", "com.github.Matoking.protontricks"
    if path := proton_path():
        return "proton", path
    return "", "Neither protontricks nor MSFS's Proton build was found. Install protontricks, " \
               "or run MSFS once from Steam."


def stage(source, prefix):
    """Copy the installer into the prefix (so every runner can reach it). A .zip is unpacked and
    its installers listed. Returns the list of installer paths inside the prefix."""
    name = os.path.splitext(os.path.basename(source))[0]
    dest = os.path.join(prefix, STAGING_REL, core.slug(name) or "installer")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    if source.lower().endswith(".zip"):
        core.extract(source, dest, log=lambda m: None)
    elif source.lower().endswith(INSTALLER_EXT):
        shutil.copy2(source, dest)
    else:
        raise core.InstallError("choose a Windows installer (.exe or .msi), or a .zip that contains one")
    found = []
    for d, _, files in os.walk(dest):
        for f in files:
            if f.lower().endswith(INSTALLER_EXT):
                found.append(os.path.join(d, f))
    if not found:
        raise core.InstallError("no .exe or .msi installer was found in this file")
    return sorted(found, key=lambda p: (p.count(os.sep), p.lower()))


def command(installer, prefix, how=None):
    """The command that runs `installer` (already inside the prefix) with the sim's Proton."""
    kind, what = how or runner()
    if not kind:
        raise core.InstallError(what)
    run = [installer]
    if installer.lower().endswith(".msi"):
        run = ["msiexec", "/i", installer]
    cwd = os.path.dirname(installer)
    if kind == "protontricks":
        return host_cmd([what, "--appid", core.STEAM_APPID] + run, cwd)
    if kind == "protontricks-flatpak":
        return host_cmd(["flatpak", "run", f"--filesystem={cwd}",
                         "--command=protontricks-launch", what, "--appid", core.STEAM_APPID] + run, cwd)
    compat = os.path.dirname(prefix.rstrip("/"))          # .../compatdata/2537590
    steam = compat.split("/steamapps/compatdata/")[0]
    env = ["env", f"STEAM_COMPAT_DATA_PATH={compat}", f"STEAM_COMPAT_CLIENT_INSTALL_PATH={steam}",
           f"SteamAppId={core.STEAM_APPID}", f"SteamGameId={core.STEAM_APPID}"]
    return host_cmd(env + [what, "run"] + run, cwd)


def start(installer, prefix, how=None):
    """Start the installer; returns the Popen (stdout+stderr merged, text)."""
    if core.sim_running():
        raise core.InstallError("close MSFS first: installers change the sim's files")
    cmd = command(installer, prefix, how)
    return subprocess.Popen(cmd, cwd=os.path.dirname(installer), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace")


# ---- portable programs: an .exe that is the whole program, and installs nothing

SKIP_TOP = {"windows", "users", "programdata", "program files", "program files (x86)"}
PROGRAMS_REL = "drive_c/users/steamuser/AppData/Local/Programs"


def snapshot(prefix, community=None):
    """What an installer would change: the programs in the prefix and the add-ons in Community, each
    with its date and size. Two equal snapshots mean that nothing was installed in between."""
    c = os.path.join(prefix, "drive_c")
    data = os.path.join(c, "users", "steamuser", "AppData")
    roots = [os.path.join(c, "Program Files"), os.path.join(c, "Program Files (x86)"),
             os.path.join(data, "Local"), os.path.join(data, "Roaming")]
    try:
        roots += [e.path for e in os.scandir(c) if e.is_dir(follow_symlinks=False)
                  and e.name.lower() not in SKIP_TOP]
    except OSError:
        pass
    seen = set()

    def note(path):
        try:
            st = os.stat(path)
            seen.add((path, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    for root in roots:
        base = root.count(os.sep)
        for d, dirs, files in os.walk(root):
            # Temp holds what running programs unpack; the sim's own folder is huge and looked at below
            dirs[:] = [] if d.count(os.sep) - base >= 4 else [
                x for x in dirs if x.lower() not in ("temp", "microsoft flight simulator 2024")]
            for f in files:
                if f.lower().endswith(".exe"):
                    note(os.path.join(d, f))
    if community:
        try:
            for e in os.scandir(community):
                note(e.path)
                note(os.path.join(e.path, "layout.json"))
        except OSError:
            pass
    return seen


def is_portable(exe, before, after):
    """True if the program that ran looks like the whole program: it changed nothing and isn't
    named like an installer."""
    name = os.path.basename(exe).lower()
    return name.endswith(".exe") and before == after and not re.search(r"setup|install|update|redist", name)


def keep(exe, prefix):
    """Move a staged portable program, with the files that came with it, to where programs are
    installed. Over an older copy, files that aren't in the new one (its settings) stay. Returns the
    path of the program there."""
    staging = os.path.join(prefix, STAGING_REL)
    folder = os.path.join(staging, os.path.relpath(exe, staging).split(os.sep)[0])
    rel = os.path.relpath(exe, folder)
    dest = os.path.join(prefix, PROGRAMS_REL, os.path.splitext(os.path.basename(exe))[0].strip(" ."))
    new = os.path.join(dest, rel)
    if os.path.lexists(dest):
        if not os.path.isfile(new):
            raise core.InstallError(f"there is already another program in {os.path.basename(dest)}")
        shutil.copytree(folder, dest, dirs_exist_ok=True)
        shutil.rmtree(folder, ignore_errors=True)
    else:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(folder, dest)
    return new


def cleanup(prefix):
    shutil.rmtree(os.path.join(prefix, STAGING_REL), ignore_errors=True)


def zip_installers(path):
    """Installer names inside a zip, without extracting (for the confirmation message)."""
    try:
        with zipfile.ZipFile(path) as zf:
            return [n for n in zf.namelist() if n.lower().endswith(INSTALLER_EXT)]
    except (OSError, zipfile.BadZipFile):
        return []
