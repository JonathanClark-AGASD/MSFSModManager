"""Renaming add-ons and liveries, in the app and in the sim.

Names live in the package's own files, so a new name shows everywhere MSFS shows it too:
  * an add-on's title: manifest.json "title" (the app's lists and MSFS's Content Manager);
  * a 2024-format livery: livery.cfg [GENERAL] name (the livery picker);
  * a 2020-format livery: aircraft.cfg [FLTSIM.0] ui_variation (the livery picker).
The first rename keeps the original name in the app's data folder, so it can be put back.
An update of the add-on brings its own name back; the kept record is then dropped.
"""
import hashlib
import json
import os
import re

from . import core

BAD = re.compile(r'["\r\n\t;\\[\]]')


def _home():
    return os.path.join(core.DATA_HOME, "names")


def clean(name):
    return re.sub(r"\s+", " ", BAD.sub("", name)).strip()


class Subject:
    """What gets renamed: a file in a package and the name entry in it."""

    def __init__(self, pkg_root, package, rel, section, key, current, what):
        self.pkg_root, self.package, self.rel = pkg_root, package, rel
        self.section, self.key, self.current, self.what = section, key, current, what

    @property
    def path(self):
        return os.path.join(self.pkg_root, self.rel)

    @property
    def record_path(self):
        h = hashlib.sha1(f"{self.package}/{self.rel}".encode()).hexdigest()[:16]
        return os.path.join(_home(), f"{core.slug(self.package) or 'pkg'}-{h}.json")

    @property
    def original(self):
        """The name before the first rename, or None when it's never been renamed (or the
        add-on was updated since and has its own name again)."""
        r = core.read_json(self.record_path)
        if not isinstance(r, dict):
            return None
        if r.get("renamed_to") != self.current:
            return None
        return r.get("original")


def for_package(p):
    return Subject(p.path, p.name, "manifest.json", None, "title", p.title, "add-on")


def for_livery(lv, community=None):
    if lv.builtin:
        return None
    community = community or core.community_path()
    root = os.path.join(community, lv.package)
    if not os.path.isdir(root):
        root = os.path.join(core.disabled_path(community), lv.package)
    if lv.legacy:
        cfg = core._ci(lv.path, "aircraft.cfg")
        return cfg and Subject(root, lv.package, os.path.relpath(cfg, root), "FLTSIM.0", "ui_variation",
                               lv.name, "livery")
    cfg = core._ci(lv.path, "livery.cfg")
    return cfg and Subject(root, lv.package, os.path.relpath(cfg, root), "GENERAL", "name", lv.name, "livery")


# ------------------------------------------------------------------ cfg editing

def _read(path):
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8", "surrogateescape")


def _write(path, text):
    tmp = path + ".mlm-tmp"
    with open(tmp, "wb") as fh:
        fh.write(text.encode("utf-8", "surrogateescape"))
    os.replace(tmp, path)


def set_cfg_value(text, section, key, value):
    """Set key = "value" in [section] (case-insensitive), keeping everything else as it is.
    value None removes the key."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    start = next((i for i, ln in enumerate(lines)
                  if ln.strip().lstrip("﻿").upper() == f"[{section.upper()}]"), None)
    if start is None:
        if value is None:
            return text
        sep = "" if text.endswith(nl) or not text else nl
        return text + sep + nl.join(["", f"[{section}]", f'{key} = "{value}"', ""])
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
    pat = re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(.*?)(\s*(;.*)?)$", re.I)
    for i in range(start + 1, end):
        m = pat.match(lines[i])
        if m:
            if value is None:
                del lines[i]
            else:
                lines[i] = f'{m.group(1)}"{value}"{m.group(3)}'
            return nl.join(lines)
    if value is not None:
        lines.insert(start + 1, f'{key} = "{value}"')
    return nl.join(lines)


def _get(subject):
    if subject.rel == "manifest.json":
        m = core.read_json(subject.path)
        return m.get(subject.key) if isinstance(m, dict) else None
    return core.cfg_value(_section(_read(subject.path), subject.section), subject.key) or None


def _section(text, section):
    m = re.search(rf"^\s*\[{re.escape(section)}\]\s*$(.*?)(?=^\s*\[|\Z)", text, re.M | re.S | re.I)
    return m.group(1) if m else ""


def _put(subject, value):
    if subject.rel == "manifest.json":
        with open(subject.path, encoding="utf-8-sig") as fh:
            m = json.load(fh)
        if value is None:
            m.pop(subject.key, None)
        else:
            m[subject.key] = value
        tmp = subject.path + ".mlm-tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(m, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, subject.path)
        return                                  # manifest.json isn't listed in layout.json
    _write(subject.path, set_cfg_value(_read(subject.path), subject.section, subject.key, value))
    core.update_layout_files(subject.pkg_root, [subject.rel])


def rename(subject, new):
    new = clean(new)
    if not new:
        raise core.InstallError("the name can't be empty")
    if not os.path.isfile(subject.path):
        raise core.InstallError(f"{subject.rel} wasn't found in the add-on")
    original = subject.original
    if original is None:
        original = _get(subject)
        had = original is not None
    else:
        had = core.read_json(subject.record_path).get("had_key", True)
    _put(subject, new)
    os.makedirs(_home(), exist_ok=True)
    with open(subject.record_path, "w") as fh:
        json.dump({"package": subject.package, "file": subject.rel, "key": subject.key,
                   "original": original if had else subject.current, "had_key": had,
                   "renamed_to": new}, fh, indent=2)
    return new


def restore(subject):
    """Put the original name back."""
    r = core.read_json(subject.record_path)
    if not isinstance(r, dict) or subject.original is None:
        raise core.InstallError("there's no original name kept for this")
    _put(subject, r["original"] if r.get("had_key", True) else None)
    os.remove(subject.record_path)
    return r["original"]
