"""Optional VirusTotal lookup for a file's SHA-256. No GTK.

Only the hash is ever sent (never the file), with the user's own free API key, which lives in a
file only they can read (`virustotal.key` in the config folder). It is not part of settings.json,
so Back Up… never includes it, and it is never written to a log or shown in a message.
The public API is limited to 4 requests a minute and 500 a day, and is for non-commercial use.
"""
import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import core

URL = "https://www.virustotal.com/api/v3/files/"
TIMEOUT = 10


def key_path():
    return os.path.join(core.CONFIG_HOME, "virustotal.key")


def load_key():
    try:
        with open(key_path()) as fh:
            return fh.read().strip()
    except OSError:
        return ""


def save_key(key):
    """Store the key readable by the user only; an empty key removes the file."""
    key = (key or "").strip()
    if not key:
        try:
            os.remove(key_path())
        except OSError:
            pass
        return
    if not key.isalnum() or len(key) > 128:
        raise ValueError("That doesn't look like an API key (letters and digits only).")
    os.makedirs(os.path.dirname(key_path()), exist_ok=True)
    fd = os.open(key_path(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(key)
    os.chmod(key_path(), 0o600)


def network_allowed():
    """False inside a Flatpak that wasn't given network access (then no lookup can work)."""
    try:
        with open("/.flatpak-info") as fh:
            text = fh.read()
    except OSError:
        return True
    for line in text.splitlines():
        if line.startswith("shares="):
            return "network" in line.split("=", 1)[1].split(";")
    return False


def available():
    """The lookup is offered only with a key and (in a Flatpak) network permission."""
    return network_allowed() and bool(load_key())


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class Report:
    status: str          # none, flagged, unknown, badkey, limit, offline, error
    flagged: int = 0     # engines that said malicious or suspicious
    total: int = 0       # engines that gave an answer

    def text(self):
        return {
            "flagged": f"VirusTotal: {self.flagged} of {self.total} scanners flagged this file. Don't run it unless you're sure.",
            "none": f"VirusTotal: none of {self.total} scanners flagged this file. That is not a guarantee it is safe.",
            "unknown": "VirusTotal has never seen this file. That doesn't mean it is clean.",
            "badkey": "VirusTotal didn't accept the API key. Check it in Preferences.",
            "limit": "VirusTotal's limit was reached (the free key allows 4 lookups a minute and 500 a day). Try again later.",
            "offline": "Couldn't reach VirusTotal (offline or too slow).",
            "error": "VirusTotal gave an answer this app couldn't read.",
        }[self.status]


def lookup(digest, key=None, opener=None):
    """Ask VirusTotal about a SHA-256. Never raises; blocks up to TIMEOUT seconds, so call it from
    a worker thread. `opener(request, timeout)` is replaceable for tests."""
    key = key or load_key()
    if not key:
        return Report("badkey")
    req = urllib.request.Request(URL + digest, headers={"x-apikey": key, "accept": "application/json",
                                                         "User-Agent": "msfs-mod-manager"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read(2_000_000))
    except urllib.error.HTTPError as e:
        return Report({404: "unknown", 401: "badkey", 403: "badkey", 429: "limit"}.get(e.code, "error"))
    except (urllib.error.URLError, OSError, TimeoutError):
        return Report("offline")
    except ValueError:
        return Report("error")
    try:
        st = data["data"]["attributes"]["last_analysis_stats"]
        flagged = int(st.get("malicious", 0)) + int(st.get("suspicious", 0))
        total = flagged + int(st.get("harmless", 0)) + int(st.get("undetected", 0))
    except (KeyError, TypeError, ValueError, AttributeError):
        return Report("error")
    return Report("flagged" if flagged else "none", flagged, total)
