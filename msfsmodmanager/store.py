"""Add-ons from the MSFS Store (in-sim Marketplace), read-only.

The sim keeps a list of every package the account has (Content.xml in a per-profile folder next to
Packages), with an on/off state per package. Store content shows up there as fs20-<id> /
fs24-<id> entries, alongside the sim's own content. Bought or free Store items are the ones
from publishers other than the sim's own studios. Their files are downloaded to the Official
folders, streamed into StreamedPackages, or not on this PC yet.
"""
import glob
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import core

# the sim's own content and the studios that make it (not Store purchases)
FIRST_PARTY = {"asobo", "microsoft", "fs", "workingtitle", "climax"}
PUBLISHER_NAMES = {"4simmers": "4Simmers", "rmstudios": "RM Studios", "pf2k": "PF2K", "bredok3d": "Bredok3d"}
_SMALL_WORDS = {"and", "of", "the", "for", "with"}
_ACRONYMS = {"acj", "atr", "sws", "tbm", "pgg", "kpit", "ai", "fbw", "pmdg"}


@dataclass
class StoreItem:
    id: str                       # package id without fs20-/fs24-
    publisher: str
    name: str
    states: dict = field(default_factory=dict)   # "2020"/"2024" -> True (on) / False (off)
    installed: bool = False       # fully downloaded into an Official folder
    streamed: bool = False        # parts kept in StreamedPackages
    size: int = 0
    content_type: str = ""
    path: str = ""                # its folder in an Official folder, when downloaded

    @property
    def enabled(self):
        return any(self.states.values())

    @property
    def made_for(self):
        return " and ".join(f"MSFS {v}" for v in sorted(self.states))


def content_list_path(community=None):
    """The sim's Content.xml (the newest one, if there are several profiles)."""
    community = community or core.community_path()
    if not community:
        return None
    roaming = os.path.dirname(os.path.dirname(community.rstrip("/")))
    found = glob.glob(os.path.join(roaming, "*", "Content.xml"))
    return max(found, key=os.path.getmtime) if found else None


def read_content_list(path):
    """[(package name, active state)] from Content.xml."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return []
    return [(p.get("name", ""), p.get("active", "")) for p in root.iter("Package")]


def _pretty(pid, publisher):
    rest = pid[len(publisher) + 1:] if pid.startswith(publisher + "-") else pid
    words = []
    for w in rest.split("-"):
        if re.search(r"\d", w) or w in _ACRONYMS:
            words.append(w.upper())          # a320, b787, atr72, dc3, f18, acj
        elif words and w in _SMALL_WORDS:
            words.append(w)
        else:
            words.append(w.capitalize())
    return " ".join(words) or pid


def _official_dirs(packages_dir):
    out = {}
    for official in ("Official2024", "Official2020", "Official"):
        for d in glob.glob(os.path.join(packages_dir, official, "*", "*")):
            if os.path.isdir(d):
                out.setdefault(os.path.basename(d).lower(), d)
    return out


def store_addons(community=None):
    community = community or core.community_path()
    if not community:
        return []
    packages_dir = os.path.dirname(community.rstrip("/"))
    items = {}
    path = content_list_path(community)
    for name, active in read_content_list(path) if path else []:
        m = re.match(r"^fs(20|24)-(.+)$", name)
        if not m:
            continue
        pid = m.group(2)
        publisher = pid.split("-", 1)[0]
        if publisher in FIRST_PARTY:
            continue
        it = items.setdefault(pid, StoreItem(pid, PUBLISHER_NAMES.get(publisher, publisher.capitalize()),
                                             _pretty(pid, publisher)))
        it.states["20" + m.group(1)] = active.lower() == "activated"
    # Marketplace packages downloaded into the Official folders (also when Content.xml is missing)
    official = _official_dirs(packages_dir)
    for key, d in official.items():
        m = core.read_json(os.path.join(d, "manifest.json"))
        if not isinstance(m, dict) or str(m.get("export_type", "")).lower() != "marketplace":
            continue
        if str(m.get("creator", "")).lower() in ("asobo studio", "asobo", "microsoft"):
            continue
        items.setdefault(key, StoreItem(key, "", key))
    for pid, it in items.items():
        d = official.get(pid.lower())
        if d:
            m = core.read_json(os.path.join(d, "manifest.json"))
            if isinstance(m, dict):
                it.name = str(m.get("title") or it.name).strip()
                it.publisher = str(m.get("manufacturer") or m.get("creator") or it.publisher).strip()
                it.content_type = str(m.get("content_type") or "")
            it.installed = True
            it.path = d
            it.size = core.tree_size(d)
        for pre in ("fs24-", "fs20-"):
            s = os.path.join(packages_dir, "StreamedPackages", pre + pid)
            if os.path.isdir(s):
                it.streamed = True
                if not it.installed:
                    it.size += core.tree_size(s)
    return sorted(items.values(), key=lambda i: (not i.enabled, i.publisher.lower(), i.name.lower()))
