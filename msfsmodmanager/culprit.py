"""Find the add-on that breaks the sim: switch some off, the person tries the sim, narrow it down.

The add-ons that were on are put in an order where whatever one needs (a livery its aircraft) comes before
it. Every check switches on only the start of that list, so nothing is ever on without what it needs, and
the culprit is the add-on whose arrival breaks the sim. Where the search stands is worked out from the
answers alone, so an answer can be taken back. After a sim update the same thing starts with a test flight:
all off, then all on, and only if that breaks the sim does it look for the culprit. What was on is saved before anything moves. No GTK here."""
import dataclasses
import json
import os
import time
from dataclasses import dataclass, field

from . import core, history

WEIGHT = 4          # an aircraft, scenery or mod is this much more suspect than a livery


class SearchError(core.InstallError):
    pass


def key(p):
    return ("2024/" if p.only2024 else "") + p.name


# ---------------------------------------------------------------- what needs what

def _airplane_folders(pkg):
    base = core._ci(pkg, "SimObjects", "Airplanes")
    try:
        return {n.lower() for n in os.listdir(base)} if base else set()
    except OSError:
        return set()


def needs(packages, liveries=()):
    """{key: keys of the add-ons it can't do without}: a livery's or mod's aircraft, and what its manifest names."""
    host, by_name = {}, {}
    for p in packages:
        by_name.setdefault(p.name.lower(), key(p))
        if p.category == "Aircraft":
            for f in _airplane_folders(p.path):
                host.setdefault(f, key(p))
    flown = {}
    for lv in liveries:
        flown.setdefault(lv.pkg_path, set()).add(lv.aircraft.lower())
    out = {}
    for p in packages:
        want = set()
        if p.category != "Aircraft":
            want = {host[f] for f in _airplane_folders(p.path) | flown.get(p.path, set()) if f in host}
        m = core.read_json(os.path.join(p.path, "manifest.json"))
        deps = m.get("dependencies") if isinstance(m, dict) else None
        for d in deps if isinstance(deps, list) else []:
            name = d.get("name") if isinstance(d, dict) else d
            if isinstance(name, str) and name.lower() in by_name:
                want.add(by_name[name.lower()])
        out[key(p)] = sorted(want - {key(p)})
    return out


def _with_needs(keys, need):
    """The keys and everything they need, whatever that needs, and so on."""
    out, todo = set(), list(keys)
    while todo:
        k = todo.pop()
        if k not in out:
            out.add(k)
            todo += need.get(k, ())
    return out


def _in_order(keys, need):
    """Each after what it needs (a circle of needs is cut anywhere)."""
    out, seen = [], set()

    def visit(k):
        if k in seen:
            return
        seen.add(k)
        for n in need.get(k, ()):
            if n in wanted:
                visit(n)
        out.append(k)
    wanted = set(keys)
    for k in keys:
        visit(k)
    return out


# ---------------------------------------------------------------- where the search stands

@dataclass
class Step:
    kind: str                                       # a check to do: "none", "all", "some", "confirm"; the end: "found", "other" or "fine"
    on: set = field(default_factory=set)            # switched on for this check
    suspects: list = field(default_factory=list)
    culprits: list = field(default_factory=list)
    left: tuple = (0, 0)                            # fewest and most checks still to do, this one included


def _split(suspects, weight):
    """How many to switch on so both parts are equally suspect: 1 to len - 1."""
    total, so_far = sum(weight[k] for k in suspects), 0
    best = (total, 1)
    for i, k in enumerate(suspects[:-1], 1):
        so_far += weight[k]
        best = min(best, (abs(total - 2 * so_far), i))
    return best[1]


def _checks(suspects, weight):
    if len(suspects) < 2:
        return 0, 0
    i = _split(suspects, weight)
    a, b = _checks(suspects[:i], weight), _checks(suspects[i:], weight)
    return 1 + min(a[0], b[0]), 1 + max(a[1], b[1])


def where(state):
    """The Step the answers so far (True: the sim works) lead to."""
    order, need, weight = state["order"], state["needs"], state["weight"]
    always, answers, known = set(state["always"]), list(state["answers"]), {}

    def ask(on):
        """The answer for this set, from before if the same one was tried; None: not known yet."""
        on = frozenset(on)
        if on not in known and answers:
            known[on] = answers.pop(0)
        return known.get(on)

    works = ask(always)
    if works is None:
        few, most = _checks(order, weight)
        return Step("none", always, order, left=(2, most + 3) if "update" in state else (few + 1, most + 2))
    if not works:
        return Step("other", always)
    if "update" in state:
        works = ask(always | set(order))
        if works is None:
            return Step("all", always | set(order), left=(1, _checks(order, weight)[1] + 2))
        if works:
            return Step("fine", always | set(order))
    out, culprits = set(), []
    while True:
        rest = [k for k in order if k not in out]
        if not rest:
            return Step("found", always, culprits=culprits)
        if culprits:
            works = ask(always | set(rest))
            if works is None:
                return Step("confirm", always | set(rest), [], culprits, (1, 1))
            if works:
                return Step("found", always | set(rest), culprits=culprits)
        lo, hi = 0, len(rest)
        while hi - lo > 1:
            mid = lo + _split(rest[lo:hi], weight)
            works = ask(always | set(rest[:mid]))
            if works is None:
                few, most = _checks(rest[lo:hi], weight)
                return Step("some", always | set(rest[:mid]), rest[lo:hi], culprits, (few, most + 1))
            lo, hi = (mid, hi) if works else (lo, mid)
        culprits.append(rest[lo])
        out |= {k for k in order if rest[lo] in _with_needs([k], need)}       # it, and what can't do without it


# ---------------------------------------------------------------- the saved search

def _file():
    return os.path.join(core.DATA_HOME, "addon-search.json")


def load():
    """The search under way, or None."""
    s = core.read_json(_file())
    if not isinstance(s, dict) or not isinstance(s.get("community"), str) or not isinstance(s.get("started"), str):
        return None
    texts = lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)
    if not all(texts(s.get(k)) for k in ("order", "always")) or not s["order"] or \
            not isinstance(s.get("titles"), dict) or not isinstance(s.get("needs"), dict) or \
            not all(texts(v) for v in s["needs"].values()) or not isinstance(s.get("weight"), dict) or \
            not all(isinstance(s["weight"].get(k), int) for k in s["order"]) or \
            not isinstance(s.get("update", ""), str) or not isinstance(s.get("answers"), list) or not all(isinstance(a, bool) for a in s["answers"]):
        return None
    return s


def _save(state):
    os.makedirs(core.DATA_HOME, exist_ok=True)
    core.write_atomic(_file(), json.dumps(state, indent=1, ensure_ascii=False))


def plan(packages, liveries=(), keep=(), update=None):
    """A new search over the add-ons that are on. keep: keys that stay on, with all they need.
    update: the sim version a test flight is for ("" if unknown); None: not a test flight."""
    on = [p for p in packages if p.enabled]
    need = needs(on, liveries)
    always = _with_needs([k for k in keep if k in need], need)
    by_risk = sorted((p for p in on if key(p) not in always),
                     key=lambda p: (p.category == "Liveries", p.title.lower(), key(p)))
    order = _in_order([key(p) for p in by_risk], need)
    if not order:
        raise SearchError("There are no add-ons to check: none are switched on" + (" apart from the ones to keep on"
                                                                                   if always else ""))
    return {**({} if update is None else {"update": update}), "community": core.community_path(), "started": time.strftime("%Y-%m-%d %H:%M"), "order": order,
            "always": sorted(always), "needs": {k: v for k, v in need.items() if v}, "answers": [],
            "weight": {key(p): 1 if p.category == "Liveries" else WEIGHT for p in by_risk},
            "titles": {key(p): p.title for p in on}}


def ours(state, community=None):
    """Whether the search belongs to the Community folder in use."""
    return os.path.realpath(state["community"]) == os.path.realpath(community or core.community_path() or "")


def out_of_place(state, packages, on):
    """The add-ons of this search that aren't switched the way `on` wants. Others are none of its business."""
    known = {*state["order"], *state["always"]}
    here = {}
    for p in packages:                              # the same name can be both on and off: leave that alone
        here.setdefault(key(p), []).append(p)
    return [ps[0] for k, ps in here.items() if k in known and len(ps) == 1 and ps[0].enabled != (k in on)]


def _switch(state, on, community=None):
    """Move what has to move, or nothing: a failure undoes the ones before it."""
    if core.sim_running():
        raise SearchError("Close MSFS first")
    if not ours(state, community):
        raise SearchError("This search belongs to another Community folder")
    done = []
    for p in sorted(out_of_place(state, core.scan_packages(community), on), key=lambda p: p.enabled):
        try:
            done.append((p, core.set_enabled(p, not p.enabled, community)))
        except (core.InstallError, OSError) as e:
            for q, path in reversed(done):
                try:
                    core.set_enabled(dataclasses.replace(q, path=path, enabled=not q.enabled), q.enabled, community)
                except (core.InstallError, OSError):
                    pass                            # out_of_place finds it again: the page offers another try
            raise SearchError(f"{p.title} couldn't be switched: {e}")
    return len(done)


def start(state, community=None):
    if load():
        raise SearchError("A search is already under way")
    if core.sim_running():
        raise SearchError("Close MSFS first")
    _save(state)                                    # before anything moves
    try:
        _switch(state, where(state).on, community)
    except SearchError:
        if not out_of_place(state, core.scan_packages(community), {*state["order"], *state["always"]}):
            os.remove(_file())                      # nothing was left changed
        raise


def set_up(state, community=None):
    """Switch the add-ons the way the current check wants them (again)."""
    return _switch(state, where(state).on, community)


def answer(state, works, community=None):
    """Record what the sim did and set up the next check. Returns the new state."""
    return _move_on(state, state["answers"] + [bool(works)], community)


def take_back(state, community=None):
    """Forget the last answer and set up its check again."""
    return _move_on(state, state["answers"][:-1], community)


def _move_on(state, answers, community):
    new = {**state, "answers": answers}
    _switch(state, where(new).on, community)        # if this fails the old answers still stand
    _save(new)
    return new


def finish(state, leave_off=(), community=None):
    """Everything back on that was on at the start, except leave_off. Ends the search."""
    _switch(state, {*state["order"], *state["always"]} - set(leave_off), community)
    history.because("Left off after the search for what breaks the sim", "on")
    os.remove(_file())
