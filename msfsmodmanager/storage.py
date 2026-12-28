"""What MSFS 2024 takes up on this PC, item by item.

Everything is grouped into a fixed set of kinds (CATEGORIES). The order is fixed so each kind
keeps its colour in the app whatever is installed.
"""
import os
import re
import shutil
import stat
from dataclasses import dataclass

from . import aircraft, core, previous

CATEGORIES = (
    ("aircraft", "Add-on aircraft"),
    ("liveries", "Liveries"),
    ("addons", "Other add-ons"),
    ("stock", "Stock aircraft"),
    ("official", "Other sim content"),
    ("streamed", "Streamed cache"),
    ("rolling", "Rolling cache"),
    ("program", "MSFS program"),
)
CATEGORY_NAMES = dict(CATEGORIES)


@dataclass
class Item:
    name: str
    category: str      # a key of CATEGORIES
    size: int
    detail: str = ""
    package: str = ""  # Community package folder, for add-ons (lets the app jump to it)
    path: str = ""     # that package's folder (Community or Community2024)
    only2024: bool = False   # in Community2024: MSFS 2024 only


@dataclass
class Report:
    items: list
    free: int = 0          # free space on the drive holding the Community folder
    drive: int = 0         # that drive's size
    cache: tuple = None    # rolling_cache(), when it can be cleared

    @property
    def total(self):
        return sum(i.size for i in self.items)

    def by_category(self):
        """[(key, label, bytes)] in the fixed order, kinds with nothing left out."""
        sums = {}
        for i in self.items:
            sums[i.category] = sums.get(i.category, 0) + i.size
        return [(k, label, sums[k]) for k, label in CATEGORIES if sums.get(k)]


def _package_kind(p):
    return {"Aircraft": "aircraft", "Liveries": "liveries"}.get(p.category, "addons")


def _official_rest(packages_dir, stock_paths):
    """Size and count of the sim's own downloaded packages that aren't a stock aircraft."""
    total = count = 0
    for official in ("Official2024", "Official2020", "Official"):
        base = os.path.join(packages_dir, official)
        try:
            stores = os.listdir(base)
        except OSError:
            continue
        for store in stores:
            sdir = os.path.join(base, store)
            try:
                names = os.listdir(sdir)
            except OSError:
                continue
            for name in names:
                path = os.path.join(sdir, name)
                if path in stock_paths or not os.path.isdir(path):
                    continue
                total += core.tree_size(path)
                count += 1
    return total, count


def program_size():
    """MSFS 2024's own install in its Steam library (what Steam reports, else counted)."""
    for lib in core.steam_libraries():
        acf = core.read_text(os.path.join(lib, "steamapps", f"appmanifest_{core.STEAM_APPID}.acf"))
        if not acf:
            continue
        m = re.search(r'"SizeOnDisk"\s+"(\d+)"', acf)
        if m and int(m.group(1)):
            return int(m.group(1))
        d = re.search(r'"installdir"\s+"([^"]+)"', acf)
        if d:
            return core.tree_size(os.path.join(lib, "steamapps", "common", d.group(1)))
    return 0


ROLLING_CACHE = "ROLLINGCACHE.CCC"


def _used(st):
    return min(st.st_size, st.st_blocks * 512)   # sparse file: count what it really uses


def rolling_cache(community=None):
    """(path, bytes it takes) of the sim's rolling cache, or None unless it's positively identified:
    a plain file of that name, not a link, in MSFS 2024's settings folder (beside its UserCfg.opt)
    in the Proton prefix the Community folder in use comes from. UserCfg.opt doesn't name another
    place for it, so nowhere else is ever looked at."""
    community = community or core.community_path()
    prefix, detected = core.find_prefix(), core.detect_community_path()
    if not (community and prefix and detected) or os.path.realpath(community) != os.path.realpath(detected):
        return None              # a folder chosen by hand may not be this sim's
    roaming = os.path.join(prefix, core.ROAMING_REL)
    path = os.path.join(roaming, ROLLING_CACHE)
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or not os.path.isfile(os.path.join(roaming, "UserCfg.opt")):
        return None
    return path, _used(st)


def clear_rolling_cache(path, community=None):
    """Delete the rolling cache file for good; the sim makes a new one. path is what the user was
    asked about: it's identified again, and the sim checked, right before deleting."""
    found = rolling_cache(community)
    if found is None or found[0] != path:
        raise core.InstallError("the rolling cache file has changed, so nothing was deleted")
    if core.sim_running():
        raise core.InstallError("close MSFS first")
    try:
        os.unlink(path)
    except OSError as e:
        raise core.InstallError(f"the rolling cache couldn't be deleted ({e.strerror})")
    return found[1]


def scan(packages=None, community=None):
    community = community or core.community_path()
    items = []
    if packages is None:
        packages = core.scan_packages(community)
    for p in packages:
        detail = [p.creator] if p.creator else []
        if p.liveries and p.category != "Aircraft":
            detail.append(f"{p.liveries} {'livery' if p.liveries == 1 else 'liveries'}")
        if not p.enabled:
            detail.append("switched off")
        items.append(Item(p.title, _package_kind(p), p.size, " · ".join(detail), p.name, p.path, p.only2024))

    for c in previous.copies(community).values():
        items.append(Item(c.title, "addons", c.size, "kept previous version" + (f", v{c.version}" if c.version else "")))

    packages_dir = os.path.dirname(community.rstrip("/"))
    local = aircraft._official_installs(packages_dir)
    for pid, (path, _sim) in local.items():
        name = aircraft.DEFAULT_NAMES.get(pid, aircraft._pretty_id(pid))
        items.append(Item(name, "stock", core.tree_size(path), "downloaded with Content Manager"))
    rest, count = _official_rest(packages_dir, {p for p, _ in local.values()})
    if rest:
        items.append(Item("Other sim content", "official", rest,
                          f"{count} packages the sim downloaded: AI traffic, airports, missions…"))
    streamed = core.tree_size(os.path.join(packages_dir, "StreamedPackages"))
    if streamed:
        items.append(Item("Streamed cache", "streamed", streamed,
                          "parts of stock aircraft and the world, kept from streaming"))
    roaming = os.path.dirname(packages_dir)
    cache = rolling_cache(community)
    try:
        rolling = cache[1] if cache else _used(os.stat(os.path.join(roaming, ROLLING_CACHE)))
    except OSError:
        rolling = 0
    if rolling:
        items.append(Item("Rolling cache", "rolling", rolling, "set its size in the sim's Data settings"))
    prog = program_size()
    if prog:
        items.append(Item("Microsoft Flight Simulator 2024", "program", prog, "the game itself, in Steam"))

    items.sort(key=lambda i: -i.size)
    report = Report(items, cache=cache)
    try:
        du = shutil.disk_usage(community)
        report.free, report.drive = du.free, du.total
    except OSError:
        pass
    return report
