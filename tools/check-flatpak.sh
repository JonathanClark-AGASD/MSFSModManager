#!/bin/sh
# Check the host-program path of the installed Flatpak: a harmless command run the way the app
# starts Steam and side programs. Starts neither Steam nor the sim and changes no settings.
# Usage: tools/check-flatpak.sh [branch]      (default: the current one). Run on the host.
set -eu
ID=io.github.JonathanClark_AGASD.MSFSModManager
BRANCH=${1:-}
exec flatpak run ${BRANCH:+--branch="$BRANCH"} --command=python3 "$ID" -I - <<'PY'
import os, sys, time
sys.path.insert(0, "/app/share/msfs-mod-manager")
from msfsmodmanager import installers, runlog, selfupdate

failed = []
def check(what, ok, got=""):
    print(("ok    " if ok else "FAIL  ") + what + (f": {got}" if got and not ok else ""))
    ok or failed.append(what)

check("running inside the Flatpak", installers.sandboxed())
proc = runlog.start(installers.host_cmd(["sh", "-c",
    'echo "d=${DISPLAY:-} w=${WAYLAND_DISPLAY:-}"; echo oops >&2; exit 7']))
code, out = proc.wait(30), proc.output()
check("a host program runs and its exit code comes back", code == 7, f"code {code}")
check("its error output comes back", "oops" in out, out)
line = next((x for x in out.splitlines() if x.startswith("d=")), "d= w=")
display, wayland = (p.split("=", 1)[1] for p in line.split(" ", 1))
check("DISPLAY reaches it", bool(display), line)
check("WAYLAND_DISPLAY reaches it", bool(wayland) or os.environ.get("XDG_SESSION_TYPE") == "x11", line)
check("no update is pending in this new sandbox", not selfupdate.updated())
mark = os.path.join(os.environ["XDG_CACHE_HOME"], "restart-check")
if os.path.exists(mark):
    os.remove(mark)
import subprocess
subprocess.run(selfupdate.restart_command("name.nobody.owns", selfupdate.branch(),
               run=("sh", "-c", f'echo "$0" > "{mark}"')), check=True, timeout=15)
for _ in range(100):
    if os.path.exists(mark) and os.path.getsize(mark):
        break
    time.sleep(0.1)
check("the restart helper outlives its caller on the host", os.path.exists(mark))
if os.path.exists(mark):
    os.remove(mark)
sys.exit(1 if failed else 0)
PY
