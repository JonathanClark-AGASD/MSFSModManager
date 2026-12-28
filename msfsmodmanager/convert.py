"""2020 → 2024 livery converter (Beta), for any aircraft in the MSFS 2024 format.

A 2020-format livery is a package with SimObjects/Airplanes/<name>/aircraft.cfg (base_container
pointing at the aircraft) and texture.<x>/*.DDS. An MSFS 2024-format aircraft only loads liveries
in its own format: SimObjects/Airplanes/<aircraft>/liveries/<group>/<name>/ with livery.cfg,
texture.exterior / texture.interior holding KTX2 files, and a thumbnail folder.

Everything aircraft-specific is learnt from the aircraft itself rather than hard-coded:
  * which texture files it uses, and in which folder (from the livery that comes with it, and
    from the image lists of its exterior / interior models in common/model/*.gltf);
  * how each texture is stored (the KTX2 descriptor and ASOBO_* metadata of the aircraft's own
    file of the same name, or of the same kind).
PROFILES covers what can't be learnt (Maddog: 2020 model names → 2024 variant tags).

The original 2020 package is kept in the app's data folder, so a conversion can be reverted.
"""
import glob
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field

from . import core, history, ktx, sorting

BETA = True
MATCH_MIN = 0.5      # share of a livery's textures the 2024 aircraft must use

PROFILES = {
    core.MADDOG_AIRCRAFT.upper(): {
        "aliases": set(core.MADDOG_VARIANTS),           # 2020 Maddog model folders
        "variants": core.MADDOG_VARIANTS,               # → required_tags
        "pkg_word": "maddogx",
        "title": "Fly the Maddog X",
        "ref_livery": ("lsh", "I-LEOX"),
        "not_creator": "LSH",                           # their own name isn't a livery author
    },
}


@dataclass
class Target:
    folder: str                    # the 2024 aircraft's folder, e.g. TU154M_NATIVE
    package: str
    base: str                      # …/SimObjects/Airplanes/<folder>
    ref_livery: str = ""           # the livery that comes with it
    placement: dict = field(default_factory=dict)   # TEXTURE.PNG.KTX2 → ["texture.exterior", …]
    refs: dict = field(default_factory=dict)        # TEXTURE.PNG.KTX2 → its own file
    common: list = field(default_factory=list)      # every KTX2 it has (for same-kind references)
    donors: dict = field(default_factory=dict)

    @property
    def profile(self):
        return PROFILES.get(self.folder.upper(), {})

    @property
    def locked(self):
        """No readable textures of its own (protected Marketplace aircraft): formats are a guess."""
        return not self.common

    @property
    def title(self):
        return self.profile.get("title") or core.pretty_aircraft(self.folder)


@dataclass
class Check:
    target: Target = None
    used: int = 0
    total: int = 0
    notes: list = field(default_factory=list)

    @property
    def ok(self):
        return self.target is not None and self.total > 0 and self.used / self.total >= MATCH_MIN


# ---------------------------------------------------------------- the 2024 aircraft

def _ktx_in(d):
    try:
        return [f for f in os.listdir(d) if f.upper().endswith(".KTX2")]
    except OSError:
        return []


def _target(package, acdir):
    folder = os.path.basename(acdir)
    t = Target(folder, os.path.basename(package), acdir)
    prof = PROFILES.get(folder.upper(), {})
    lv_cfgs = sorted(glob.glob(os.path.join(acdir, "liveries", "*", "*", "livery.cfg")))
    if prof.get("ref_livery"):
        want = os.path.join(acdir, "liveries", *prof["ref_livery"], "livery.cfg")
        lv_cfgs = [c for c in lv_cfgs if c == want] + [c for c in lv_cfgs if c != want]
    if not lv_cfgs:
        return None
    t.ref_livery = os.path.dirname(lv_cfgs[0])
    # where its own livery keeps each texture
    for sub in sorted(os.listdir(t.ref_livery)):
        sd = os.path.join(t.ref_livery, sub)
        if sub.lower().startswith("texture") and os.path.isdir(sd):
            for f in _ktx_in(sd):
                t.placement.setdefault(f.upper(), [])
                if sub not in t.placement[f.upper()]:
                    t.placement[f.upper()].append(sub)
                t.refs.setdefault(f.upper(), os.path.join(sd, f))
    # textures the exterior / interior models use
    ext, inte = set(), set()
    for g in glob.glob(os.path.join(acdir, "common", "model", "*.gltf")):
        j = core.read_json(g) or {}
        names = {re.split(r"[\\/]", i.get("uri", ""))[-1].upper() for i in j.get("images", [])}
        inside = re.search(r"interior|cockpit|cabin|(^|[_\-.])int([_\-.]|$)", os.path.basename(g).lower())
        (inte if inside else ext).update(names)
    # a texture goes where the aircraft's own livery keeps it, plus where its models use it
    for stem in ext | inte:
        subs = t.placement.setdefault(stem, [])
        if stem in ext and "texture.exterior" not in subs:
            subs.insert(0, "texture.exterior")
        if stem in inte and stem not in ext and "texture.interior" not in subs:
            subs.append("texture.interior")
    common_tex = core._ci(acdir, "common", "texture")
    if common_tex:
        for f in sorted(_ktx_in(common_tex), key=lambda n: (not n.upper().startswith("BCW_"), n.upper())):
            t.refs.setdefault(f.upper(), os.path.join(common_tex, f))
            t.common.append(os.path.join(common_tex, f))
        t.donors = ktx.collect_donor_dfds(common_tex)
    t.common += [p for p in t.refs.values() if p not in t.common]
    for sub in {s for subs in t.placement.values() for s in subs}:
        sd = os.path.join(t.ref_livery, sub)
        if os.path.isdir(sd):
            for vk, dfd in ktx.collect_donor_dfds(sd).items():
                t.donors.setdefault(vk, dfd)
    return t


def targets(community=None):
    """Every aircraft in Community or Community2024 that's in the MSFS 2024 format (has a livery
    of its own)."""
    community = community or core.community_path()
    out = []
    names = []
    for folder in (community, core.community2024_path(community)):
        try:
            names += [(n, os.path.join(folder, n)) for n in sorted(os.listdir(folder))]
        except OSError:
            continue
    for name, pkg in names:
        airplanes = core._ci(pkg, "SimObjects", "Airplanes")
        if name.startswith(".") or not airplanes or not core._is_aircraft_package(airplanes):
            continue
        for ac in sorted(os.listdir(airplanes)):
            acdir = os.path.join(airplanes, ac)
            if os.path.isdir(os.path.join(acdir, "liveries")):
                t = _target(pkg, acdir)
                if t:
                    out.append(t)
    return out


def _norm(name):
    n = re.sub(r"[^a-z0-9]", "", name.lower())
    return re.sub(r"(native|msfs2024|2024|nv)$", "", n)


def _livery_textures(cfg):
    raw = core.read_text(cfg)
    d = os.path.dirname(cfg)
    tex = core.cfg_value(raw, "texture")
    tdir = core._ci(d, "texture." + tex) if tex else None
    if not tdir:
        cands = sorted(p for p in glob.glob(os.path.join(d, "texture*")) if os.path.isdir(p))
        tdir = cands[0] if cands else None
    files = [f for f in os.listdir(tdir) if f.upper().endswith(".DDS")] if tdir else []
    return tdir, files


def _ktx_name(dds):
    return dds.upper()[:-4] + ".KTX2"


def check(cfg, all_targets=None):
    """Which 2024 aircraft a 2020 livery (its aircraft.cfg) belongs to, and whether it can be
    converted for it."""
    all_targets = targets() if all_targets is None else all_targets
    raw = core.read_text(cfg)
    base = core.cfg_value(raw, "base_container").replace("/", "\\").split("\\")[-1]
    _, files = _livery_textures(cfg)
    stems = {_ktx_name(f) for f in files}
    cands = []
    for t in all_targets:
        nb, nt = _norm(base), _norm(t.folder)
        named = base.upper() in t.profile.get("aliases", ()) or bool(
            nb and (nb == nt or nt.startswith(nb) or nb.startswith(nt)))
        cands.append((named, len(stems & set(t.placement)), t))
    if not cands:
        return Check(total=len(stems), notes=["No aircraft in the MSFS 2024 format is installed."])
    named, used, t = max(cands, key=lambda c: (c[0], c[1]))
    best = Check(t, used, len(stems))
    if not named and not best.ok:
        return Check(total=len(stems), notes=["No installed 2024-format aircraft uses this livery's textures."])
    best.notes.append(f"{best.used} of {best.total} textures match {best.target.title}.")
    if not best.ok:
        best.notes.append("Too few match: the 2024 aircraft was probably remodelled, so this paint "
                          "wouldn't line up.")
    if best.target.locked:
        best.notes.append("The aircraft's own textures are locked, so their format has to be guessed. "
                          "Check the result in the sim.")
    return best


# ---------------------------------------------------------------- converting

def _ref_for(stem, t):
    if stem in t.refs:
        return t.refs[stem]
    s = stem.upper()
    role = "BUMP|NORM" if re.search(r"BUMP|NORM", s) else "METALLIC|COMP" if re.search(r"METALLIC|COMP", s) \
        else None
    for p in t.common:
        name = os.path.basename(p).upper()
        if (role and re.search(role, name)) or (not role and re.search(r"ALBEDO", name)):
            return p
    for p in t.common:
        if not re.search(r"BUMP|NORM|METALLIC|COMP", os.path.basename(p).upper()):
            return p
    return t.common[0] if t.common else None


def keep_home():
    return os.path.join(core.DATA_HOME, "converted")


def records():
    """{converted package name: record} for every conversion that can still be reverted."""
    out = {}
    for f in glob.glob(os.path.join(keep_home(), "*", "record.json")):
        r = core.read_json(f)
        if isinstance(r, dict) and r.get("package"):
            out[r["package"]] = r
    return out


def convert(cfg, target, community=None, replace=False, log=print, original=None, move_original=False,
            root=None, folder=None):
    """Convert the 2020 livery whose aircraft.cfg is `cfg` for `target`. `original` is the 2020
    package folder to keep for Revert (moved there when it's in Community, else copied).
    `folder`: where the new package goes (default Community). Returns the new package's path."""
    community = community or core.community_path()
    folder = folder or community
    raw = core.read_text(cfg)
    prof = target.profile
    base = core.cfg_value(raw, "base_container").replace("/", "\\").split("\\")[-1].upper()
    tag = prof.get("variants", {}).get(base, "")
    reg = core.cfg_value(raw, "atc_id") or os.path.basename(os.path.dirname(cfg))
    tdir, files = _livery_textures(cfg)
    if not tdir:
        raise core.InstallError("no texture folder found in this livery")
    variation = core.cfg_value(raw, "ui_variation") or core.cfg_value(raw, "title") or reg
    airline = core.cfg_value(raw, "icao_airline") or core.cfg_value(raw, "atc_parking_codes").split(",")[0]
    author = core.cfg_value(raw, "ui_createdby") or "community"
    creator = core.slug(author if author.upper() != prof.get("not_creator", "\0") else "community")
    word = prof.get("pkg_word") or core.slug(re.sub(r"[_\- ]?(native|msfs2024|2024)$", "", target.folder, flags=re.I))
    pkg_name = f"{creator}-{word}-livery-{core.slug(reg)}"
    staged = os.path.join(folder, f".mlm-staging-{pkg_name}")
    shutil.rmtree(staged, ignore_errors=True)
    liv = os.path.join(staged, "SimObjects", "Airplanes", target.folder, "liveries", creator, reg)
    label = core.VARIANT_LABEL.get(tag, "") if tag else ""
    log(f"Converting {variation} ({reg}{', ' + label if label else ''}) to the MSFS 2024 format"
        + (" (Beta converter)" if BETA and not prof else ""))
    if target.locked:
        log("  The aircraft's own textures are locked: texture formats are guessed")
    try:
        made = 0
        for f in sorted(files):
            stem = _ktx_name(f)
            subs = target.placement.get(stem)
            if not subs:
                log(f"  skipped {f} (not used by the 2024 aircraft)")
                continue
            ref = _ref_for(stem, target)
            if not ref:
                raise core.InstallError("the 2024 aircraft has no textures to copy the format from")
            for sub in subs:
                os.makedirs(os.path.join(liv, sub), exist_ok=True)
                vk, w, h, mips = ktx.dds_to_ktx2(os.path.join(tdir, f), ref, os.path.join(liv, sub, stem),
                                                 target.donors)
            made += 1
            log(f"  {stem.replace('.PNG.KTX2', '').replace('.KTX2', '')}  {w}×{h}")
        if not made:
            raise core.InstallError("none of this livery's textures are used by the 2024 aircraft")
        thumbs = {f.lower(): os.path.join(tdir, f) for f in os.listdir(tdir) if f.lower().startswith("thumbnail")}
        src = thumbs.get("thumbnail.png") or thumbs.get("thumbnail.jpg") or thumbs.get("thumbnail_small.jpg")
        if src:
            os.makedirs(os.path.join(liv, "thumbnail"), exist_ok=True)
            for name in ("thumbnail.png", "thumbnail_side.png", "thumbnail_button.png"):
                core._to_png(thumbs.get(name) or src, os.path.join(liv, "thumbnail", name))
        lines = ["[VERSION]", "major =1", "minor =0", "", "[GENERAL]", f'name="{variation}"', ""]
        if tag:
            lines += ["[Selection]", f'required_tags="{tag}"', ""]
        lines += ["[FLTSIM.0]", f'atc_id="{reg}"', f'icao_airline="{airline}"',
                  f'atc_parking_types="{core.cfg_value(raw, "atc_parking_types") or "GATE"}"',
                  f'atc_parking_codes="{core.cfg_value(raw, "atc_parking_codes")}"', ""]
        with open(os.path.join(liv, "livery.cfg"), "w") as fh:
            fh.write("\n".join(lines))
        if root is not None:
            core._aircraft_image(root, staged, reg)
        core.write_manifest(staged, f"{target.title} - {variation}", author)
        core.write_layout(staged)
    except Exception:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    new = core._place(staged, community, pkg_name, replace, log, folder=folder)
    if original:
        _keep(original, os.path.basename(new), target, move_original, log)
    return new


def _keep(original, new_pkg, target, move, log):
    home = os.path.join(keep_home(), new_pkg)
    shutil.rmtree(home, ignore_errors=True)
    dst = os.path.join(home, "original", os.path.basename(original.rstrip("/")))
    os.makedirs(os.path.dirname(dst))
    if move:
        shutil.move(original, dst)
    else:
        shutil.copytree(original, dst)
    with open(os.path.join(home, "record.json"), "w") as fh:
        rec = {"package": new_pkg, "original": os.path.basename(dst), "aircraft": target.folder,
               "converted": time.strftime("%Y-%m-%d %H:%M"), "moved_from_community": move}
        if move and core.is_2024_folder(os.path.dirname(original.rstrip("/"))):
            rec["folder"] = core.COMMUNITY2024     # Revert puts it back there
        json.dump(rec, fh, indent=2)
    log("  The original 2020 version is kept, so this can be reverted")


def convert_installed(livery, community=None, log=print, all_targets=None):
    """Convert an installed 2020-format livery; its package is kept for Revert."""
    community = community or core.community_path()
    cfg = os.path.join(livery.path, "aircraft.cfg")
    c = check(cfg, all_targets)
    if not c.ok:
        raise core.InstallError(" ".join(c.notes))
    pkg = livery.pkg_path if livery.folder else core.find_package(livery.package, community)
    if not pkg:
        raise core.InstallError(f"{livery.package} isn't installed any more")
    # the converted livery stays in the folder the original was in (Community or Community2024)
    home = core.community2024_path(community) if core.is_2024_folder(os.path.dirname(pkg)) else community
    new = convert(cfg, c.target, community, True, log, original=pkg, move_original=True, folder=home)
    sorting.carry(pkg, new)
    history.because("Converted to the 2024 format", "added", "removed")
    return new


def revert(package, community=None):
    """Put the original 2020 version back and remove the converted one (to the trash)."""
    community = community or core.community_path()
    rec = records().get(package)
    if not rec:
        raise core.InstallError("there's no original kept for this livery")
    home = os.path.join(keep_home(), package)
    orig = os.path.join(home, "original", rec["original"])
    if not os.path.isdir(orig):
        raise core.InstallError("the kept original is missing")
    back_to = core.community2024_path(community) if rec.get("folder") == core.COMMUNITY2024 else community
    dest = os.path.join(back_to, rec["original"])
    if os.path.exists(dest):
        raise core.InstallError(f"something named {rec['original']} is already in {os.path.basename(back_to)}")
    for where, _ in core.addon_folders(community):
        p = os.path.join(where, package)
        if os.path.isdir(p):
            core.trash(p)
    os.makedirs(back_to, exist_ok=True)
    shutil.move(orig, dest)
    shutil.rmtree(home, ignore_errors=True)
    sorting.carry(package, dest)
    history.because("Reverted to the original", "added", "removed")
    return dest
