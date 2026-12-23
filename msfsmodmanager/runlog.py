"""Keep the end of what a started program prints, so a failure can say why.

The program writes into a small helper process, not into the app: the helper keeps only the last
part in an unnamed file. A long-running program can't stall on a full pipe, nothing grows without
limit, and it carries on unharmed after the app closes. GTK-free.
"""
import os
import re
import subprocess
import sys
import tempfile

LIMIT = 8000      # bytes kept
LINES = 60        # lines shown

_KEEP = """
import os, sys
limit, buf = int(sys.argv[1]), b""
while True:
    got = os.read(0, 65536)
    if not got:
        break
    buf = (buf + got)[-limit:]
    try:
        os.pwrite(1, buf, 0)
        os.ftruncate(1, len(buf))
    except OSError:       # keep draining: the program must never block on us
        pass
"""


def start(cmd, **kwargs):
    """subprocess.Popen(cmd) with stdout and stderr kept: proc.output() returns their last part."""
    store = tempfile.TemporaryFile()
    keeper = subprocess.Popen([sys.executable, "-I", "-c", _KEEP, str(LIMIT)], stdin=subprocess.PIPE,
                              stdout=store, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=keeper.stdin,
                                stderr=keeper.stdin, start_new_session=True, **kwargs)
    finally:
        keeper.stdin.close()      # the program holds the only writing end now

    def output():
        try:
            keeper.wait(timeout=1)     # it ends once the program and its children have
        except subprocess.TimeoutExpired:
            pass                       # something it started is still running: show what's there
        return os.pread(store.fileno(), LIMIT, 0).decode("utf-8", "replace")
    proc.output = output
    return proc


def clean(text, private=()):
    """Text fit to show and copy: the home folder reads ~ and `private` names are hidden."""
    home = os.path.expanduser("~")
    homes = {home, os.path.realpath(home)}
    # Atomic desktops: the host may say /home/you where the sandbox says /var/home/you, or the reverse
    homes |= {h[4:] for h in homes if h.startswith("/var/home/")}
    homes |= {"/var" + h for h in homes if h.startswith("/home/")}
    for h in sorted(homes, key=len, reverse=True):
        if len(h) > 1:
            for form in (h, h.replace("/", "\\"), h.replace("/", "\\\\")):
                text = re.sub(re.escape(form) + r"(?![\w.-])", "~", text)
    for name in private:
        text = text.replace(name, "…")
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    text = "".join(c for c in text if c in "\n\t" or c.isprintable())
    return "\n".join(text.strip("\n").splitlines()[-LINES:])[-LIMIT:]


def private_names():
    """The user's gamertag folder(s) in the sim's settings folder, which are never shown."""
    from . import companions
    try:
        d = companions.settings_dir()
        return [n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n, "Content.xml"))] if d else []
    except OSError:
        return []


def details(code, output):
    """What goes under Details: the exit code, then the last of what the program printed."""
    text = clean(output, private_names())
    return f"Exit code {code}\n\n{text or 'The program printed nothing.'}"
