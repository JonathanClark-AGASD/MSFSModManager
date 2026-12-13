"""Aircraft: installed add-on aircraft (Community) and the sim's own stock aircraft.

MSFS 2024 streams its stock aircraft. The ones it has downloaded so far sit in
Packages/StreamedPackages as encrypted archives, so only their package names can be read.
"""
import os
import re
from dataclasses import dataclass, field

from . import core

# Readable names for stock aircraft package ids (fs20-/fs24- prefix removed).
DEFAULT_NAMES = {
    "asobo-aircraft-208b-grand-caravan-ex": "Cessna 208B Grand Caravan EX",
    "asobo-aircraft-at802": "Air Tractor AT-802",
    "asobo-aircraft-b737max": "Boeing 737 MAX 8",
    "asobo-aircraft-b7478i": "Boeing 747-8 Intercontinental",
    "asobo-aircraft-bonanza-g36": "Beechcraft Bonanza G36",
    "asobo-aircraft-c152": "Cessna 152",
    "asobo-aircraft-c172sp-as1000": "Cessna 172 Skyhawk (G1000)",
    "asobo-aircraft-cabri-g2": "Guimbal Cabri G2",
    "asobo-aircraft-cap10c": "Mudry CAP 10 C",
    "asobo-aircraft-cj4": "Cessna Citation CJ4",
    "asobo-aircraft-cl415": "Canadair CL-415",
    "asobo-aircraft-da40-ng": "Diamond DA40 NG",
    "asobo-aircraft-da62": "Diamond DA62",
    "asobo-aircraft-dg1001-e": "DG Flugzeugbau DG-1001e",
    "asobo-aircraft-dr400": "Robin DR400/100 Cadet",
    "asobo-aircraft-e330": "Extra 330LT",
    "asobo-aircraft-es30": "Heart Aerospace ES-30",
    "asobo-aircraft-fa18e": "Boeing F/A-18E Super Hornet",
    "asobo-aircraft-flightdesignct": "Flight Design CTSL",
    "asobo-aircraft-flydoo": "Flydoo",
    "asobo-aircraft-h125": "Airbus H125",
    "asobo-aircraft-hotairballoon": "Hot Air Balloon",
    "asobo-aircraft-icon": "Icon A5",
    "asobo-aircraft-kingair350": "Beechcraft King Air 350i",
    "asobo-aircraft-l39-reno": "Aero L-39 Albatros (Reno)",
    "asobo-aircraft-ls8": "Schempp-Hirth LS8-18",
    "asobo-aircraft-nxcub": "CubCrafters NX Cub",
    "asobo-aircraft-p51d-reno": "P-51D Mustang (Reno)",
    "asobo-aircraft-pitts": "Pitts Special S-2S",
    "asobo-aircraft-pitts-s1-reno": "Pitts S-1 (Reno)",
    "asobo-aircraft-pitts-s2-rufus": "Pitts S-2 \"Rufus\"",
    "asobo-aircraft-pitts-s2-sam": "Pitts S-2 \"Sam\"",
    "asobo-aircraft-savage-cub": "Zlin Savage Cub",
    "asobo-aircraft-skyship600": "Skyship 600 Airship",
    "asobo-aircraft-t6-reno": "T-6 Texan (Reno)",
    "asobo-aircraft-tbm930": "Daher TBM 930",
    "asobo-aircraft-vl3": "JMB VL-3",
    "asobo-aircraft-xcub": "CubCrafters XCub",
    "microsoft-aircraft-a10c": "Fairchild A-10C Thunderbolt II",
    "microsoft-aircraft-a310-300": "Airbus A310-300",
    "microsoft-aircraft-a320neo": "Airbus A320neo",
    "microsoft-aircraft-a321": "Airbus A321neo",
    "microsoft-aircraft-a330": "Airbus A330",
    "microsoft-aircraft-a400m": "Airbus A400M Atlas",
    "microsoft-aircraft-aircrane": "Erickson S-64 Air-Crane",
    "microsoft-aircraft-archer": "Piper PA-28-181 Archer",
    "microsoft-aircraft-bell407": "Bell 407",
    "microsoft-aircraft-belugaxl": "Airbus BelugaXL",
    "microsoft-aircraft-blimp": "Blimp",
    "microsoft-aircraft-boom-xb1": "Boom XB-1",
    "microsoft-aircraft-c185f-skywagon": "Cessna 185F Skywagon",
    "microsoft-aircraft-c400-corvalis": "Cessna 400 Corvalis",
    "microsoft-aircraft-cap4": "Piel CP.301 / CAP 4",
    "microsoft-aircraft-cgs-hawk-arrow-ii": "CGS Hawk Arrow II",
    "microsoft-aircraft-dc3": "Douglas DC-3",
    "microsoft-aircraft-dhc2": "de Havilland DHC-2 Beaver",
    "microsoft-aircraft-dhc6": "de Havilland DHC-6 Twin Otter",
    "microsoft-aircraft-dracox": "Draco X",
    "microsoft-aircraft-ec135": "Airbus EC135",
    "microsoft-aircraft-edge540": "Zivko Edge 540",
    "microsoft-aircraft-edge540v2": "Zivko Edge 540 V2",
    "microsoft-aircraft-g-21": "Grumman G-21 Goose",
    "microsoft-aircraft-hughes-h4-hercules": "Hughes H-4 Hercules",
    "microsoft-aircraft-jetson-one": "Jetson ONE",
    "microsoft-aircraft-jn4": "Curtiss JN-4 Jenny",
    "microsoft-aircraft-joby": "Joby S4",
    "microsoft-aircraft-magni-m24": "Magni M24 Orion",
    "microsoft-aircraft-mxs": "MX Aircraft MXS",
    "microsoft-aircraft-optica": "Edgley EA-7 Optica",
    "microsoft-aircraft-pa28-236-dakota": "Piper PA-28-236 Dakota",
    "microsoft-aircraft-pc12-ngx": "Pilatus PC-12 NGX",
    "microsoft-aircraft-pilatus-pc6": "Pilatus PC-6 Porter",
    "microsoft-aircraft-r66": "Robinson R66",
    "microsoft-aircraft-s12g": "Scoda S-12G",
    "microsoft-aircraft-sf50": "Cirrus Vision Jet SF50",
    "microsoft-aircraft-skyrascal": "Sky Rascal",
    "microsoft-aircraft-spirit-of-st-louis": "Ryan NYP \"Spirit of St. Louis\"",
    "microsoft-aircraft-uh1h": "Bell UH-1H Huey",
    "microsoft-aircraft-volocity": "Volocopter VoloCity",
    "microsoft-aircraft-wright-flyer": "Wright Flyer",
}

# Packages under -aircraft- that aren't flyable aircraft of their own
_NOT_AIRCRAFT = re.compile(r"(livery|liveries|-passive|-common|-temp$|simattachmentlib)")


@dataclass
class DefaultAircraft:
    package_id: str     # without fs20-/fs24-
    name: str
    maker: str          # who ships it in the sim (Asobo, Microsoft, …)
    sim: str            # "2024" or "2020" (made for)
    installed: bool = False   # fully downloaded to this PC (Official folders), not only streamed
    size: int = 0


@dataclass
class InstalledAircraft:
    package: core.Package
    folders: list = field(default_factory=list)   # SimObjects/Airplanes/<folder> names
    liveries: int = 0


def _pretty_id(pid):
    rest = pid.split("-aircraft-", 1)[-1]
    words = rest.replace("_", "-").split("-")
    return " ".join(w.upper() if len(w) <= 4 and any(c.isdigit() for c in w) else w.capitalize() for w in words)


def _official_installs(packages_dir):
    """{package id: (path, made-for)} for stock aircraft fully downloaded into Official2024/2020
    (folder names may end in -temp while the sim keeps them up to date)."""
    out = {}
    for official, sim in (("Official2024", "2024"), ("Official2020", "2020"), ("Official", "2024")):
        base = os.path.join(packages_dir, official)
        try:
            stores = os.listdir(base)
        except OSError:
            continue
        for store in stores:
            try:
                names = os.listdir(os.path.join(base, store))
            except OSError:
                continue
            for name in names:
                pid = re.sub(r"-temp$", "", re.sub(r"^fs(20|24)-", "", name))
                if "-aircraft-" in pid and not _NOT_AIRCRAFT.search(pid):
                    out.setdefault(pid, (os.path.join(base, store, name), sim))
    return out


def default_aircraft(community=None):
    """Stock aircraft on this PC: streamed ones the sim has fetched, plus fully downloaded ones."""
    community = community or core.community_path()
    packages_dir = os.path.dirname(community.rstrip("/"))
    streamed = os.path.join(packages_dir, "StreamedPackages")
    found = {}
    try:
        names = sorted(os.listdir(streamed))
    except OSError:
        names = []
    for name in names:
        m = re.match(r"^fs(20|24)-(.+)$", name)
        if not m or "-aircraft-" not in m.group(2) or _NOT_AIRCRAFT.search(m.group(2)):
            continue
        found.setdefault(m.group(2), "2024" if m.group(1) == "24" else "2020")
    local = _official_installs(packages_dir)
    for pid, (_, sim) in local.items():
        found.setdefault(pid, sim)
    out = []
    for pid, sim in found.items():
        maker = pid.split("-aircraft-")[0].replace("-", " ").title()
        a = DefaultAircraft(pid, DEFAULT_NAMES.get(pid, _pretty_id(pid)), maker, sim)
        if pid in local:
            a.installed = True
            a.size = core.tree_size(local[pid][0])
        out.append(a)
    return sorted(out, key=lambda a: (not a.installed, a.name.lower()))


def installed_aircraft(packages=None, liveries=None, community=None):
    """Add-on aircraft in Community and Community2024 (and switched-off ones), with their livery counts."""
    community = community or core.community_path()
    packages = core.scan_packages(community) if packages is None else packages
    liveries = core.scan(community) if liveries is None else liveries
    out = []
    for p in packages:
        if p.category != "Aircraft":
            continue
        airplanes = core._ci(p.path, "SimObjects", "Airplanes")
        folders = sorted(os.listdir(airplanes)) if airplanes else []
        upper = {f.upper() for f in folders}
        count = sum(1 for lv in liveries if lv.aircraft.upper() in upper)
        out.append(InstalledAircraft(p, folders, count))
    return sorted(out, key=lambda a: a.package.title.lower())
