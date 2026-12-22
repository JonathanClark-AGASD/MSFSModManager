"""Switching and removing several add-ons and liveries at once (no GTK)."""
import dataclasses
from dataclasses import dataclass, field

from . import core


@dataclass
class Item:
    """One ticked row. package is what its switch moves (None: it has no switch); livery is what
    its remove button takes out (None: it removes the whole package)."""
    key: str
    label: str
    size: int = 0
    package: object = None
    livery: object = None

    @property
    def pack_path(self):
        """The package a livery row is part of."""
        return self.livery.pkg_path if self.livery is not None else ""


def dedupe(items):
    """Each row once, and no livery whose whole package is ticked too."""
    items = list({i.key: i for i in items}.values())
    whole = {i.package.path for i in items if i.livery is None and i.package is not None}
    return [i for i in items if i.livery is None or i.pack_path not in whole]


def switchable(items, state):
    """The packages that switching the items on or off would move, each once."""
    out = {}
    for i in dedupe(items):
        if i.package is not None and i.package.enabled != state:
            out.setdefault(i.package.path, i.package)
    return list(out.values())


@dataclass
class Switched:
    state: bool
    done: list = field(default_factory=list)      # (package as it was, new path)
    failed: list = field(default_factory=list)    # (title, why)

    def undo(self, community=None):
        """Put back what changed. Returns (title, why) for any that couldn't be."""
        failed = []
        for p, path in reversed(self.done):
            try:
                core.set_enabled(dataclasses.replace(p, path=path, enabled=self.state), not self.state, community)
            except (core.InstallError, OSError) as e:
                failed.append((p.title, str(e)))
        self.done = []
        return failed


def switch(items, state, community=None):
    res = Switched(state)
    for p in switchable(items, state):
        try:
            res.done.append((p, core.set_enabled(p, state, community)))
        except (core.InstallError, OSError) as e:
            res.failed.append((p.title, str(e)))
    return res


def _each(removals, fn):
    failed = []
    for r in removals:
        try:
            fn(r)
        except (core.InstallError, OSError) as e:
            failed.append((r.label, str(e)))
    if failed:
        raise core.InstallError(describe(failed))


@dataclass
class Removed:
    """Several removals that undo and finish as one (same interface as core.Removal)."""
    label: str
    removals: list = field(default_factory=list)
    failed: list = field(default_factory=list)

    def undo(self):
        # newest first: a package emptied by the batch must be back before its earlier liveries
        _each(self.removals[::-1], lambda r: r.undo())

    def finish(self, permanent=False):
        _each(self.removals, lambda r: r.finish(permanent=permanent))


def remove(items, community=None):
    res = Removed("")
    names = []
    for i in dedupe(items):
        try:
            if i.livery is not None:
                res.removals.append(core.remove(i.livery, community))
            else:
                res.removals.append(core.remove_package(i.package, community))
            names.append(i.label)
        except (core.InstallError, OSError) as e:
            res.failed.append((i.label, str(e)))
    res.label = names[0] if len(names) == 1 else f"{len(names)} items"
    return res


def describe(failed, limit=8):
    """One line per failure, shortened if there are many."""
    lines = [f"• {name}: {why}" for name, why in failed[:limit]]
    if len(failed) > limit:
        lines.append(f"…and {len(failed) - limit} more")
    return "\n".join(lines)


def name_list(items, limit=10):
    lines = [f"• {i.label}" for i in items[:limit]]
    if len(items) > limit:
        lines.append(f"…and {len(items) - limit} more")
    return "\n".join(lines)
