"""Notice that the Flatpak was updated while the app is open, and start the new version.

A running sandbox keeps the old /app, but Flatpak marks a replaced deployment with /app/.updated.
No new permission is needed. Outside Flatpak there is nothing to notice. GTK-free.
"""
import configparser
import os
import subprocess

from . import installers

MARKER = "/app/.updated"

# Wait for the old app to let go of its bus name (or it would only be woken up again), then start.
_RESTART = r"""
setsid -f sh -c '
  i=0
  sleep 0.5
  while [ $i -lt 150 ] && gdbus call --session --dest org.freedesktop.DBus \
      --object-path /org/freedesktop/DBus --method org.freedesktop.DBus.NameHasOwner "$0" 2>/dev/null |
      grep -q true; do
    sleep 0.2
    i=$((i+1))
  done
  exec "$@"
' "$@" >/dev/null 2>&1
"""


def updated(marker=MARKER):
    if os.environ.get("MLM_UPDATED"):     # screenshot testing
        return True
    return installers.sandboxed() and os.path.exists(marker)


def branch(info="/.flatpak-info"):
    """The branch this sandbox runs, such as stable."""
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(info)
        return cp.get("Instance", "branch", fallback="")
    except configparser.Error:
        return ""


def restart_command(app_id, run_branch, run=("flatpak", "run")):
    target = f"{app_id}//{run_branch}" if run_branch else app_id
    cmd = installers.host_cmd(["sh", "-c", _RESTART, "sh", app_id, *run, target])
    return [a for a in cmd if a != "--watch-bus"]      # it has to outlive the app


def restart(app_id):
    """Arrange for the new version to start once this one has quit. Raises if that can't be done."""
    subprocess.run(restart_command(app_id, branch()), check=True, timeout=15,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
