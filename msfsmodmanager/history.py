"""What changed among the add-ons, and when (no GTK).

Not written down by each thing that changes add-ons, but found by comparing: every time the app
reads the add-on folders it looks for differences with the last time. So nothing is missed, not even
what a Windows installer or a file manager did. Something that wants its changes explained calls
because() first; the next look adds that to what it finds.

An entry: t (when), what (a key of KINDS), name (package folder; "" for the sim), title, old, new,
and sometimes why, or since (found at the app's start: it happened between since and t).
"""
import json
import os
import time

from . import core

KINDS = ("added", "removed", "version", "again", "files", "back", "on", "folder", "liveries", "sim")
OPPOSITE = {"added": "removed", "removed": "added"}
MAX = 3000
TAKEN_BACK = 120         # seconds: a change undone this soon was a slip (or Undo), and isn't history
FRESH = 600              # seconds between writing down "nothing changed"

_why = ("", ())
_told = {}
_looked = False


def tell(name, what):
    """For a change that comparing can't show, as the version number stayed the same: "files" (an
    update) or "back". None takes it back."""
    _told[name] = what


def because(text, *kinds):
    """Why the changes of these kinds that the next look finds were made."""
    global _why
    _why = (text, kinds)


def _file():
    return os.path.join(core.DATA_HOME, "history.json")


def _text(v, limit=300):
    return "".join(c if c.isprintable() else " " for c in v)[:limit] if isinstance(v, str) else ""


def _time(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1 << 40 else 0


def clean(got):
    """Only well-formed entries, oldest first."""
    out = []
    for e in got if isinstance(got, list) else []:
        if not isinstance(e, dict) or e.get("what") not in KINDS or not _time(e.get("t")):
            continue
        c = {"t": _time(e["t"]), "what": e["what"], **{k: _text(e.get(k)) for k in ("name", "title", "old", "new")}}
        if not c["title"]:
            continue
        if _text(e.get("why")):
            c["why"] = _text(e["why"])
        if _time(e.get("since")):
            c["since"] = _time(e["since"])
        out.append(c)
    return sorted(out, key=lambda e: e["t"])[-MAX:]


def _load():
    got = core.read_json(_file())
    got = got if isinstance(got, dict) else {}
    got["entries"] = clean(got.get("entries"))
    now = got.get("now") if isinstance(got.get("now"), dict) else {}
    got["now"] = {n: s for n, s in now.items() if isinstance(s, dict)}
    return got


def _save(got):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    got["entries"] = got["entries"][-MAX:]
    core.write_atomic(_file(), json.dumps(got, ensure_ascii=False))


def entries():
    """Oldest first."""
    return _load()["entries"]


def add_all(more):
    """Entries from a backup, added to the ones here. Returns how many are new."""
    got = _load()
    new = [e for e in clean(more) if e not in got["entries"]]
    got["entries"] = clean(got["entries"] + new)
    _save(got)
    return len(new)


def sim_updated(old, new, when=None):
    got = _load()
    got["entries"] = clean(got["entries"] + [
        {"t": when or int(time.time()), "what": "sim", "name": "", "title": "MSFS", "old": old, "new": new}])
    _save(got)


def _state(p, stamp):
    return {"title": p.title, "version": p.version, "on": "on" if p.enabled else "off",
            "folder": core.COMMUNITY2024 if p.only2024 else "Community", "liveries": str(p.liveries), "stamp": stamp}


def _differences(name, old, new, last, told=None):
    title = (new or old).get("title") or name
    if old is None or new is None:
        yield {"what": "added" if new else "removed", "name": name, "title": title,
               "old": "" if new else old.get("version", ""), "new": new["version"] if new else ""}
        return
    fresh = new["stamp"] != old.get("stamp") and new["stamp"] >= last     # not a date a restore brought
    if new["version"] != old.get("version"):
        yield {"what": "version", "name": name, "title": title, "old": old.get("version", ""), "new": new["version"]}
    elif told:
        yield {"what": told, "name": name, "title": title, "old": new["version"], "new": new["version"]}
    elif fresh:
        yield {"what": "again", "name": name, "title": title, "old": new["version"], "new": new["version"]}
    for what in ("on", "folder"):
        if new[what] != old.get(what):
            yield {"what": what, "name": name, "title": title, "old": old.get(what, ""), "new": new[what]}
    if new["liveries"] != old.get("liveries") and new["version"] == old.get("version") and not fresh and not told:
        yield {"what": "liveries", "name": name, "title": title, "old": old.get("liveries", ""), "new": new["liveries"]}


def _took_back(entries, e):
    """If e undoes what just happened to the same add-on, forget both."""
    for i in range(len(entries) - 1, -1, -1):
        was = entries[i]
        if e["t"] - was["t"] > TAKEN_BACK:
            return False
        if was["name"] == e["name"] and was["what"] == OPPOSITE.get(e["what"], e["what"]):
            if e["what"] not in ("again", "files") and (was["old"], was["new"]) == (e["new"], e["old"]) and "since" not in was:
                del entries[i]
                return True
            return False
    return False


def look(packages, installed=None, community=None, now=None):
    """Compare the add-ons with the last look, and write down what changed. installed: {name: when}
    for what this app installed (sorting.py). The first look has nothing to compare with: it starts
    the history off with those dates."""
    global _why, _looked
    (why, kinds), _why = _why, ("", ())
    first, _looked = not _looked, True
    told = {n: w for n, w in _told.items() if w}
    _told.clear()
    now = int(time.time() if now is None else now)
    community = os.path.realpath(community or core.community_path() or "/")
    installed = installed or {}
    got = _load()
    state = {p.name: _state(p, int(installed.get(p.name, 0))) for p in packages}
    before, last = got["now"], _time(got.get("at"))
    if not last or got.get("community") != community:       # first time, or another sim folder
        if not last and not got["entries"]:
            got["entries"] = clean([{"t": s["stamp"], "what": "added", "name": n, "title": s["title"], "old": "",
                                     "new": s["version"]} for n, s in state.items() if s["stamp"]])
        got.update(community=community, now=state, at=now)
        _save(got)
        return
    if state == before and not told:
        if now - last > FRESH:
            _save({**got, "at": now})
        return
    for name in sorted({*state, *before}, key=str.lower):
        for e in _differences(name, before.get(name), state.get(name), last, told.get(name)):
            e["t"] = now
            if why and e["what"] in kinds:
                e["why"] = why
            elif first:
                e["since"] = last
            if not _took_back(got["entries"], e):
                got["entries"].append(e)
    got.update(now=state, at=now)
    _save(got)


# ---------------------------------------------------------------- in words

def _v(version):
    return f"v{version}" if version else ""


def describe(e):
    """What happened, without the add-on's name."""
    old, new, what = e["old"], e["new"], e["what"]
    if what == "added":
        return f"Installed {_v(new)}".strip()
    if what == "removed":
        return f"Removed {_v(old)}".strip()
    if what == "version":
        verb = {"newer": "Updated", "older": "Went back"}.get(core.compare_versions(old, new), "Changed")
        return f"{verb}: {_v(old) or 'no version'} → {_v(new) or 'no version'}"
    if what == "again":
        return f"Installed again {_v(new)}".strip()
    if what == "files":
        return "Updated, with the same version number" + (f" ({_v(new)})" if new else "")
    if what == "back":
        return "Went back to the other copy" + (f" (also {_v(new)})" if new else "")
    if what == "on":
        return f"Switched {new}"
    if what == "folder":
        return f"Moved to {new}" + (" (MSFS 2024 only)" if new == core.COMMUNITY2024 else "")
    if what == "liveries":
        return f"Liveries in it: {old or '0'} → {new or '0'}"
    return f"The sim was updated: {old} → {new}"


def groups(items):
    """Newest first: lists of entries that belong together, such as all that a profile switched off."""
    out = []
    for e in sorted(items, key=lambda e: -e["t"]):
        def alike(o):
            return (o["t"], o["what"], o.get("why"), o.get("since"), o["new"] if o["what"] in ("on", "folder") else "")
        if out and alike(out[-1][0]) == alike(e) and e["what"] != "sim":
            out[-1].append(e)
        else:
            out.append([e])
    return out


def heading(group):
    """A group of several, in one line."""
    n, e = len(group), group[0]
    did = {"added": "installed", "removed": "removed", "version": "changed version", "again": "installed again",
           "files": "updated", "back": "went back to the other copy",
           "on": f"switched {e['new']}", "folder": f"moved to {e['new']}", "liveries": "changed liveries"}[e["what"]]
    return f"{n} add-ons {did}"


def matching(items, query):
    words = query.lower().split()
    return [e for e in items if all(w in f"{e['title']} {e['name']} {describe(e)} {e.get('why', '')}".lower() for w in words)]
