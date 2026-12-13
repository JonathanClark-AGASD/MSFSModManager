"""Livery pictures: choose which image the app and MSFS's livery picker show.

The chosen image is cropped and scaled into the livery's thumbnail files (the sizes MSFS 2024
expects), and the package's layout.json is updated. The author's originals are kept in the app's
data folder so "Restore Original" can put them back. Extra images that came with a download
(screenshots, posters) are kept there too, as choices.
"""
import hashlib
import os
import shutil

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio  # noqa: E402

from . import core  # noqa: E402

IMAGE_EXT = (".png", ".jpg", ".jpeg")
# MSFS 2024 native liveries: thumbnail/<name> → size (Asobo's own aircraft use these)
NATIVE_SIZES = {"thumbnail.png": (720, 344), "thumbnail_button.png": (830, 260),
                "thumbnail_side.png": (930, 340)}
MIN_SIZE = 200   # smaller images aren't offered as choices


def pictures_home():
    return os.path.join(core.DATA_HOME, "pictures")


def _key(livery):
    if getattr(livery, "key", None):
        return livery.key
    if getattr(livery, "folder", ""):     # Community or Community2024: same key either way
        rel = os.path.relpath(livery.path, livery.pkg_path)
    else:
        rel = os.path.relpath(livery.path, os.path.join(core.community_path(), livery.package)) \
            if livery.path.startswith(core.community_path()) else os.path.basename(livery.path)
    return os.path.join(core.slug(livery.package) or "pkg", core.slug(rel) or "livery")


def _dir(livery, sub):
    return os.path.join(pictures_home(), _key(livery), sub)


def download_dir(package):
    return os.path.join(pictures_home(), core.slug(package) or "pkg", "_download")


def _size(path):
    try:
        _, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
        return w, h
    except Exception:
        return 0, 0


def _digest(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- which files a livery shows

def thumbnail_targets(livery):
    """[(path, (w, h), format)] the picture is written to. Native: the thumbnail folder's files
    (standard sizes; extra thumbnail_*.png keep their own size). 2020-style: thumbnail.* in the
    texture folder, keeping its size and format."""
    if getattr(livery, "targets", None) is not None:
        return livery.targets
    out = _livery_targets(livery)
    pkg_thumb = (getattr(livery, "extra", None) or {}).get("package_thumb")
    if pkg_thumb and os.path.isfile(pkg_thumb):
        out.append(_keep_size(pkg_thumb, (412, 170)))
    return out


def _livery_targets(livery):
    out = []
    tdir = core._ci(livery.path, "thumbnail")
    if tdir or not livery.legacy:
        tdir = tdir or os.path.join(livery.path, "thumbnail")
        existing = {f.lower(): f for f in (os.listdir(tdir) if os.path.isdir(tdir) else [])}
        for name, size in NATIVE_SIZES.items():
            out.append((os.path.join(tdir, existing.get(name, name)), size, "png"))
        for low, real in existing.items():
            if low.endswith(".png") and low.startswith("thumbnail") and low not in NATIVE_SIZES:
                w, h = _size(os.path.join(tdir, real))
                if w and h:
                    out.append((os.path.join(tdir, real), (w, h), "png"))
        return out
    if livery.thumbnail:
        w, h = _size(livery.thumbnail)
        fmt = "png" if livery.thumbnail.lower().endswith(".png") else "jpeg"
        return [(livery.thumbnail, (w or 412, h or 170), fmt)]
    return []


def has_custom(livery):
    return os.path.isdir(_dir(livery, "original"))


def choices(livery):
    """Images offered for this livery: current picture, the author's original, your own images
    and images that came with the download. Duplicates removed. [(path, label)]"""
    out, seen = [], set()

    def add(path, label):
        if not os.path.isfile(path) or not path.lower().endswith(IMAGE_EXT):
            return
        w, h = _size(path)
        if min(w, h) < MIN_SIZE // 2 or max(w, h) < MIN_SIZE:
            return
        d = _digest(path)
        if d in seen:
            return
        seen.add(d)
        out.append((path, label))

    if livery.thumbnail:
        add(livery.thumbnail, "Current")
    orig = _dir(livery, "original")
    for d, _, files in sorted(os.walk(orig)):
        for f in sorted(files):
            add(os.path.join(d, f), "Original")
    for sub, label in ((_dir(livery, "mine"), "Your image"), (download_dir(livery.package), "From the download")):
        if os.path.isdir(sub):
            for f in sorted(os.listdir(sub)):
                add(os.path.join(sub, f), label)
    tdir = core._ci(livery.path, "thumbnail")
    if tdir:
        for f in sorted(os.listdir(tdir)):
            add(os.path.join(tdir, f), "From the livery")
    for path, label in getattr(livery, "extra_choices", ()):
        add(path, label)
    return out


# ---------------------------------------------------------------- image work

def load(path):
    """Read an image. (Through a stream: some GdkPixbuf builds refuse long paths with new_from_file.)"""
    stream = Gio.File.new_for_path(path).read(None)
    try:
        pb = GdkPixbuf.Pixbuf.new_from_stream(stream, None)
    finally:
        stream.close(None)
    return pb.apply_embedded_orientation() or pb


def fill(src, w, h):
    """Scale src to cover w×h, then crop the middle. Returns a Pixbuf."""
    pb = load(src)
    sw, sh = pb.get_width(), pb.get_height()
    scale = max(w / sw, h / sh)
    nw, nh = max(w, round(sw * scale)), max(h, round(sh * scale))
    scaled = pb.scale_simple(nw, nh, GdkPixbuf.InterpType.HYPER)
    x, y = (nw - w) // 2, (nh - h) // 2
    return scaled.new_subpixbuf(x, y, w, h).copy()


def crop_note(src, w=720, h=344):
    """How much of the image the MSFS picker crop leaves out, as a short note ('' when little)."""
    sw, sh = _size(src)
    if not sw or not sh:
        return ""
    target, have = w / h, sw / sh
    if have < target * 0.9:
        lost = 1 - have / target
        return f"The top and bottom are cropped ({round(lost * 100)}% of the height)"
    if have > target * 1.1:
        lost = 1 - target / have
        return f"The sides are cropped ({round(lost * 100)}% of the width)"
    return ""


def add_own_image(livery, src):
    """Keep a copy of the user's own image with this livery's choices. Returns the copy's path."""
    if not src.lower().endswith(IMAGE_EXT):
        raise core.InstallError("choose a PNG or JPG image")
    w, h = _size(src)
    if not w:
        raise core.InstallError("this file couldn't be read as an image")
    mine = _dir(livery, "mine")
    os.makedirs(mine, exist_ok=True)
    dst = os.path.join(mine, f"{_digest(src)[:10]}{os.path.splitext(src)[1].lower()}")
    shutil.copy2(src, dst)
    return dst


def _rel(pkg, path):
    return os.path.relpath(path, pkg).replace(os.sep, "/")


def _backup(livery, targets, pkg):
    """Keep the author's files (by their path in the package) and which files the change wrote."""
    orig = _dir(livery, "original")
    if os.path.isdir(orig):
        return
    os.makedirs(orig)
    existed, touched = [], []
    for path, _, _ in targets:
        rel = _rel(pkg, path)
        touched.append(rel)
        if os.path.isfile(path):
            dst = os.path.join(orig, "files", rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(path, dst)
            existed.append(rel)
    with open(os.path.join(orig, ".existed"), "w") as fh:
        fh.write("\n".join(existed))
    with open(os.path.join(orig, ".targets"), "w") as fh:
        fh.write("\n".join(touched))


# ---------------------------------------------------------------- an aircraft's own picture

def package_thumbnail(package):
    """The package's own ContentInfo picture, or None."""
    ci = core._ci(package.path, "ContentInfo", package.name)
    return ci and next((os.path.join(ci, f) for f in os.listdir(ci) if f.lower() == "thumbnail.jpg"), None)


class AircraftPicture:
    """An add-on aircraft's picture, handled like a livery's: the package thumbnail (the app's
    lists and MSFS's Content Manager) and its default livery's thumbnails (the aircraft selection
    screen in MSFS)."""
    builtin = False
    legacy = False

    def __init__(self, package, liveries=()):
        self.kind = "aircraft" if package.category == "Aircraft" else "package"
        self.package = package.name
        self.path = package.path
        self.pkg_root = package.path       # also right when the add-on is switched off
        self.name = package.title
        self.thumbnail = package.thumbnail
        self.key = os.path.join(core.slug(package.name) or "pkg", "_aircraft")
        self.targets, self.extra_choices = _aircraft_targets(package, liveries)


def _jpeg_or_png(path):
    return "png" if path.lower().endswith(".png") else "jpeg"


def _keep_size(path, fallback):
    w, h = _size(path)
    return (path, (w or fallback[0], h or fallback[1]), _jpeg_or_png(path))


def _fltsim0_texture(cfg_text):
    """The texture folder suffix of [FLTSIM.0] in an aircraft.cfg ('' = plain texture folder)."""
    sect = None
    for line in cfg_text.splitlines():
        line = line.split(";", 1)[0].strip()
        if line.startswith("["):
            sect = line.strip("[]").strip().upper()
        elif sect == "FLTSIM.0" and "=" in line:
            k, v = line.split("=", 1)
            if k.strip().lower() == "texture":
                return v.strip().strip('"').strip()
    return None


def _aircraft_targets(package, liveries):
    pkg = package.path
    targets, extras, seen = [], [], set()

    def add(t):
        if os.path.normcase(t[0]) not in seen:
            seen.add(os.path.normcase(t[0]))
            targets.append(t)

    thumb = package_thumbnail(package)
    if thumb:
        add(_keep_size(thumb, (412, 170)))
    if package.category != "Aircraft":     # other add-ons: just the package picture
        if not thumb:                      # none yet: give it one where MSFS's Content Manager looks
            ci = core._ci(pkg, "ContentInfo") or os.path.join(pkg, "ContentInfo")
            d = core._ci(ci, package.name) or os.path.join(ci, package.name)
            add((os.path.join(d, "Thumbnail.jpg"), (412, 170), "jpeg"))
        for d, dirs, files in os.walk(pkg):   # pictures the author put in the package (not textures)
            depth = os.path.relpath(d, pkg).count(os.sep) + (d != pkg)
            dirs[:] = [x for x in dirs if depth == 0 and x.lower() == "contentinfo" or depth == 1]
            for f in sorted(files):
                full = os.path.join(d, f)
                if f.lower().endswith(IMAGE_EXT) and os.path.normcase(full) not in seen:
                    extras.append((full, "From the add-on"))
            if len(extras) >= 40:
                break
        return targets, extras
    own = [lv for lv in liveries if lv.package == package.name and lv.builtin]
    for lv in own:                       # 2024-style aircraft: the livery that comes with it
        for t in thumbnail_targets(lv):
            add(t)
    airplanes = core._ci(pkg, "SimObjects", "Airplanes")
    if not own and airplanes:            # 2020-style: each aircraft's [FLTSIM.0] texture folder
        for ac in sorted(os.listdir(airplanes)):
            cfg = core._ci(airplanes, ac, "aircraft.cfg")
            tex = _fltsim0_texture(core.read_text(cfg)) if cfg else None
            if tex is None:
                continue
            tdir = core._ci(airplanes, ac, f"texture.{tex}" if tex else "texture")
            if not tdir:
                continue
            for f in sorted(os.listdir(tdir)):
                low = f.lower()
                if low.startswith("thumbnail") and low.endswith(IMAGE_EXT):
                    add(_keep_size(os.path.join(tdir, f), (412, 170)))
    if airplanes:                        # every livery's picture in the package is a good choice
        for d, _, files in os.walk(airplanes):
            for f in files:
                low = f.lower()
                if low.startswith("thumbnail") and not low.startswith("thumbnail_small") and low.endswith(IMAGE_EXT):
                    extras.append((os.path.join(d, f), "From the aircraft"))
                    if len(extras) >= 40:
                        break
    return targets, extras


def _pkg_dir(livery, community):
    if getattr(livery, "folder", ""):
        return livery.pkg_path
    return os.path.join(community, livery.package)


def apply(livery, src, community=None):
    """Make `src` the livery's picture in the app and in MSFS."""
    community = community or core.community_path()
    if livery.builtin:
        raise core.InstallError("liveries that come with the aircraft can't be changed")
    targets = thumbnail_targets(livery)
    if not targets:
        raise core.InstallError("this livery has no picture files to change")
    pkg = getattr(livery, "pkg_root", None) or _pkg_dir(livery, community)
    _backup(livery, targets, pkg)
    for path, (w, h), fmt in targets:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".mlm-tmp"
        opts = (["quality"], ["92"]) if fmt == "jpeg" else ([], [])
        fill(src, w, h).savev(tmp, fmt, *opts)
        os.replace(tmp, path)
    core.update_layout_files(pkg, [_rel(pkg, p) for p, _, _ in targets])


def restore(livery, community=None):
    """Put the author's original picture back."""
    community = community or core.community_path()
    orig = _dir(livery, "original")
    if not os.path.isdir(orig):
        return
    pkg = getattr(livery, "pkg_root", None) or _pkg_dir(livery, community)
    existed = set(core.read_text(os.path.join(orig, ".existed")).splitlines())
    recorded = core.read_text(os.path.join(orig, ".targets")).splitlines()
    touched = []
    for rel in recorded or [_rel(pkg, p) for p, _, _ in thumbnail_targets(livery)]:
        path = os.path.join(pkg, rel)
        if rel in existed:
            src = os.path.join(orig, "files", rel)
        elif os.path.basename(rel) in existed:      # backups from before per-path keeping
            src = os.path.join(orig, os.path.basename(rel))
        else:
            src = None
        if src and os.path.isfile(src):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy2(src, path)
        elif not src and os.path.exists(path):
            os.remove(path)                          # a file the change added
        touched.append(rel)
    core.update_layout_files(pkg, touched)
    shutil.rmtree(orig)


def keep_download_images(root, claimed, packages):
    """Save images from a download that weren't installed (screenshots, posters) as choices for
    the packages it installed. Package-internal images are already reachable."""
    imgs = []
    for d, _, files in os.walk(root):
        if any(d == c or d.startswith(c + os.sep) for c in claimed):
            continue
        for f in files:
            if f.lower().endswith(IMAGE_EXT):
                p = os.path.join(d, f)
                w, h = _size(p)
                if max(w, h) >= MIN_SIZE:
                    imgs.append(p)
    for pkg in packages:
        name = os.path.basename(pkg.rstrip("/"))
        dst = download_dir(name)
        shutil.rmtree(dst, ignore_errors=True)
        if not imgs:
            continue
        os.makedirs(dst)
        for i, p in enumerate(imgs[:24]):
            shutil.copy2(p, os.path.join(dst, f"{i:02d}-{os.path.basename(p)}"))


PackagePicture = AircraftPicture   # same thing for any add-on: kind says which
