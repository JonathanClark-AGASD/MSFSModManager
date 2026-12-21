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


def cleanup(prefix):
    shutil.rmtree(os.path.join(prefix, STAGING_REL), ignore_errors=True)


def zip_installers(path):
    """Installer names inside a zip, without extracting (for the confirmation message)."""
    try:
        with zipfile.ZipFile(path) as zf:
            return [n for n in zf.namelist() if n.lower().endswith(INSTALLER_EXT)]
    except (OSError, zipfile.BadZipFile):
        return []
