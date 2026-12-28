# MSFS 24 Mod Manager

> **Early build (v0.3, before 1.0).** It works on the developer's own setup, but it hasn't
> been tested widely yet. Expect rough edges, keep copies of downloads you care about, and
> please [report problems](../../issues). Things may change before 1.0.

A Linux desktop app for installing and managing **Microsoft Flight Simulator 2024**
liveries and add-ons when the sim runs through Steam and Proton.

Drop a downloaded `.zip`, `.rar` or `.7z` on the window. The app finds the package inside,
checks it, fixes its file list if the author's is wrong and puts it in your Community folder.

MSFS 2024 reads two add-on folders: **Community**, for add-ons shared with MSFS 2020, and
**Community2024** (since Sim Update 4), for 2024-only add-ons that MSFS 2020 ignores. The app
lists both, and marks add-ons from Community2024 with a **2024 only** tag. New installs go to
Community; updating an add-on that's already in Community2024 replaces it there.

Every tab has a side menu on the left for what it lists.

- **Aircraft** tab: your add-on aircraft with their livery counts, plus the stock aircraft MSFS has
  downloaded or streams (side menu: your add-ons, downloaded, streamed).
- **Liveries** tab: every livery in Community and Community2024, with each aircraft in the side menu. Under
  **Maddog X** are MD-82 / MD-83 / MD-88; this replaces the Fly the Maddog X's own livery
  manager, which doesn't run under Proton. Each livery package has an on/off switch, and a pack
  with several liveries is one row that opens to show them (switch, rename, picture or remove the
  whole pack there). Switched-off liveries stay listed, dimmed.
- **Storage** tab: how much space Flight Simulator takes on this PC in total, split by kind (add-on
  aircraft, liveries, other add-ons, stock aircraft, other sim content, streamed and rolling cache,
  the game itself), then every item biggest first. The side menu is the bar's colour key and
  filters the list by kind. Also shows free space on the drive.
  **Clear Rolling Cache** (only with the sim closed) deletes the cache file; MSFS makes it again.
- **Picture size:** Small, Medium or Large pictures in the lists. Switch it under
  the search field at the top right of the Aircraft, Liveries and Add-ons tabs, or from
  the menu.
- **Search** on every tab: by livery name, registration, airline, package, aircraft or maker.
- Each livery shows how much space it takes, with a total per aircraft.
- **Keyboard shortcuts:** Ctrl+F search, Ctrl+O Install, Ctrl+1 to 5 tabs; Ctrl+? lists them.
- **Sort** (same three tabs): by name, size or date added, remembered per tab. What the app installed
  is tagged **New** for a week.
- **Select** (Aircraft, Liveries and Add-ons tabs): tick several, then switch them on, switch them
  off or remove them together, with one confirmation and one Undo.
- **Add-ons** tab: scenery, utilities and other add-ons that aren't aircraft or liveries, with a
  side menu for each kind, search, an on/off switch and a remove button. Under **With the sim**:
  **MSFS Store** lists what you have from the in-sim Marketplace (maker, made for 2020 or 2024, on
  or off, downloaded or streamed; read-only, the sim manages those).
- **Duplicate airports** (Add-ons tab): scenery add-ons that bring the same airport (read from the
  airport codes in their scenery files), or a Community airport you also have from the MSFS Store,
  are marked, and **Conflicts** lists them with **Keep This One** to switch the other copies off.
  Duplicates are the usual cause of GSX and scenery problems.
- **Health Check** (Add-ons tab): looks for the usual reasons an add-on doesn't show up in the
  sim: packages one folder too deep, missing or outdated `layout.json` files, liveries whose
  aircraft isn't installed or is switched off, empty or stray folders, and the app's own leftover
  work files. **Move Up**, **Rebuild**, **Switch On**, **Remove** or **Clean Up** fixes each one
  while the sim is closed, with **Undo** for most.
- **Controls** tab: the control layouts MSFS has saved, by controller, and what each lever, button and key
  does in plain words. Add a note to a layout, mark the aircraft you use it for (shown on the Aircraft
  tab), search by action, compare two layouts, or save a copy of them all and see what changed since.
  The sim's own files are only read, never changed.
- **Troubleshooting tab:** finds the add-on that breaks the sim. It switches add-ons off in rounds, you say whether
  MSFS works, and it narrows it down. Everything goes back to how it was. It also notices a sim update, and offers
  a test flight without and with your add-ons.
- **What Changed** (menu, Troubleshooting tab): a history of what was installed, updated, removed and switched, and
  of the sim's updates, day by day.
- **Check a Controller…** (Controls tab): a live view of every axis and button, and three short tests that
  look for drift, flickering, short travel, dropouts, one control disturbing another, and buttons that
  count twice. Axes and buttons can have your own names. Results can be saved to compare before and after a repair.
- **Throttle Stops** (Controls tab): set the A32NX's idle, climb, TO GA and other stops from the real levers, and keep
  one calibration per throttle.
- **Launch MSFS** (top bar): starts the sim through Steam, optionally after switching to a profile
  from its menu, then starts the Linux side programs switched to start with it.
- **Launch in VR…** (in the Launch MSFS menu): for a headset used with
  [WiVRn](https://github.com/WiVRn/WiVRn). It opens WiVRn, waits until the headset is connected and only
  then starts the sim, because MSFS can't use a headset that was connected after it started. **Launch
  MSFS** also asks first if WiVRn is open without a headset.
- **Side Programs** (Add-ons tab): the Windows programs MSFS starts with it (its `exe.xml`), such as
  CabinSim, CrossCheck or an aircraft's helper app. Switch one off, take it off the list, or
  **Add Program…** from the ones installed in the sim's Windows setup. **Launch** starts one right
  away in the sim's Windows setup, whether MSFS is running or not. Windows programs can have start
  options, and Linux programs (such as AppImages) can be listed too, to start with **Launch** or, with
  their switch on, with the sim. The app keeps a copy of the
  sim's original `exe.xml` in its data folder.
- **When something fails:** a failed launch, side program or installer shows the program's own
  error output under **Details**, with **Copy**. Install errors link to the matching Help page.
- **Back Up… / Restore…** (menu): saves your settings, profiles, side programs, control notes, renames, pictures,
  `exe.xml`, Maddog X settings and the originals of converted liveries in one file, and puts back the
  parts you choose, for example after a reinstall. The add-ons themselves aren't in it, only a list of
  them. The programs it would put on your lists are shown before you confirm, and a restore can be undone.
- **Rename:** the pencil button on a livery or add-on changes its name, here and in the sim (the
  livery picker, or the Content Manager). **Restore Original Name** puts it back. An update of the
  add-on brings its own name back.
- **Pictures for any add-on:** scenery and other add-ons get a picture too, even when they came
  without one (it's added where the sim's Content Manager looks for it).
- **Install…** sits at the top left on every tab; its arrow holds **Run Windows Installer…**.
- **Storage → jump:** the arrow on an add-on in the Storage list opens it where it's managed,
  highlighted.
- **Help** (menu, or F1): how to install each kind of add-on by hand, with this PC's own Community
  path to copy.
- **2020 → 2024 livery converter (Beta):** a livery made for MSFS 2020 won't load in an aircraft
  that's in the MSFS 2024 format. When one is installed for such an aircraft (Fly the Maddog X,
  Tu-154M and others), the app offers **Convert**. It works out the aircraft's texture names,
  folders and formats from the aircraft itself, and first checks that the livery fits: if too few
  of its textures match (a remodelled aircraft), it isn't offered. The original 2020 version is
  kept, so a converted livery (tagged **Converted**) can be put back with **Revert to Original**.
  It's in beta: check the result in the sim.

It's written from scratch around the public MSFS package formats. It doesn't include or
change any aircraft developer's files or software.

## Install

### Flatpak (any distro, Steam Deck)

Install from the app's own update channel, so new versions arrive with `flatpak update`
or in your software centre (Discover, GNOME Software, Steam Deck desktop mode):

```bash
flatpak install --user https://jonathanclark-agasd.github.io/MSFSModManager/io.github.JonathanClark_AGASD.MSFSModManager.flatpakref
```

Or download the `.flatpak` file from the [latest release](../../releases) and install it with
`flatpak install --user <file>` (that copy doesn't update itself). The app isn't on Flathub. To build it yourself instead, run this from this folder (needs `flatpak-builder`, or the
`org.flatpak.Builder` Flatpak):

```bash
flatpak-builder --user --install --install-deps-from=flathub --force-clean build-dir io.github.JonathanClark_AGASD.MSFSModManager.yml
```

### From source

Needs Python 3.10+, PyGObject, GTK 4 and libadwaita 1.7 or newer (Fedora 42+, Arch,
Bazzite, Ubuntu 25.10+), plus `7z` or `unrar` for `.rar` and `.7z` files.

```bash
./msfs-mod-manager
```

## Where it looks for the sim

The app finds the Steam version of MSFS 2024 in any Steam library: native or Flatpak Steam,
on your home drive or another drive. It reads the sim's own setting for where packages
live, so a moved Community folder is found too.

If it can't find the sim, it asks you to pick the Community folder (one outside a sim `Packages`
folder has to be confirmed; your home folder, a whole drive, Documents and the like are refused). You can change it any
time in **Menu → Preferences**. Start the sim once first so it creates the folder.

The Flatpak can see Steam's usual folders and drives under `/run/media`, `/media` and
`/mnt`. If your Community folder is somewhere else, give it access first:

```bash
flatpak override --user --filesystem=/path/to/your/Community/.. io.github.JonathanClark_AGASD.MSFSModManager
```

## What an install does

| Download contains | What happens |
|---|---|
| A complete package (`manifest.json`), any aircraft or add-on | Copied in. `layout.json` is rebuilt if it doesn't match the files. A bundled `MSFSLayoutGenerator.exe` is left out. |
| A bare Maddog X livery (`livery.cfg` and `texture.*`, made for the Maddog's own manager) | Wrapped into a package, with the Load Manager picture and file put where the aircraft expects them. |
| An MSFS 2020-style Maddog X livery (DDS textures) | Converted to the 2024 format. The textures are rewrapped as KTX2 without re-encoding, so there's no quality loss. |

- **Safety:** a download that contains programs or scripts (`.exe`, `.dll`, `.bat` and so on) is
  not installed as it is. The app lists them and offers **Install Without Them** (left out of the
  installed copy, never run, your download untouched); the command line needs `--skip-scripts`.
  Before installing a livery, the app warns if its aircraft isn't installed, with **Install Anyway**.
  JavaScript inside a package is allowed, since MSFS runs it in the sim's own UI.
  Archive entries that would land outside the target folder are refused.
- **Leftovers:** parts of a download that aren't Community packages, such as optional
  core-file patches, are listed as not installed.
- **Replacing:** installing a livery that's already present asks before replacing it. A tick keeps the old version, so
  **Go Back** can swap the two again (off by default: it takes as much space as the add-on).
- **Removing:** **Remove** shows an **Undo** button for a few seconds, then moves the files to
  your desktop trash, where they can still be restored. **Delete Permanently** frees the space
  straight away and can't be undone. Liveries that ship with an aircraft are marked
  *Included* and can't be removed on their own.
- **Updating:** installing a newer version of something you have is offered as an update
  (for example v1.2 → v1.3). Older or identical versions ask before replacing.
- **Big installs:** a progress bar shows how far along it is. The app checks free space first,
  and moves extracted files instead of copying them when they're on the same drive.
- **Switching off:** an add-on that's switched off moves to `Community-disabled`, next to
  Community, where MSFS doesn't load it. Switching it back on moves it back. Add-ons from
  Community2024 wait in `Community2024-disabled` instead, so they go back to Community2024.
- **Profiles:** in the Add-ons tab, **Profiles → Save Current Setup** remembers which add-ons
  are on. Switching to a profile turns add-ons on and off to match. Add-ons installed after
  the profile was saved are left alone.
- **Livery pictures:** the picture button on a livery picks the image it shows, in the app and
  in MSFS's livery picker. Choices are the current picture, screenshots that came with the download
  (kept for installs from v0.3 on), and **Use Your Own Image…** for any PNG or JPG. The image is
  cropped and scaled to the sizes MSFS uses, with a preview first. **Restore Original** puts the
  author's picture back.
- **Aircraft pictures:** the picture button on an add-on aircraft (Aircraft or Add-ons tab) changes the
  picture it shows in the app, in MSFS's Content Manager and in MSFS's aircraft selection (its
  default livery's picture), with the same choices, preview and **Restore Original**. An aircraft
  update from its developer may put their picture back.
- On the **Add-ons** tab, the picture button on a single-livery package changes the livery's picture
  and the package's; on other add-ons it changes the picture shown in the list and Content Manager.
- **Maddog X settings:** the gear button on the Maddog X row of the Aircraft tab adjusts cockpit sound volumes,
  cockpit lighting, crew callouts and a few other options in the aircraft's settings file. A
  copy of the original file is kept, and a Maddog X update may reset these.
- **After changes:** restart MSFS so it picks them up. The app warns you when the sim is running.

## Windows installers

Some add-ons only come as Windows installers (Navigraph, FSUIPC, PMDG, Orbx and others).
**Run Windows Installer…** (the arrow next to Install…, or the menu) runs one inside MSFS 2024's own Proton
prefix, the same Windows setup the sim runs in, so it installs where the sim expects. It uses
`protontricks` when it's installed, otherwise the Proton build Steam uses for MSFS. Pick a `.exe`,
a `.msi`, or a `.zip` that contains one; the app asks before running it. If the program ran but installed
nothing (some are a single `.exe` with no installer), the app offers to keep it under Side Programs.

You can also drop an `.exe` or `.msi` on the window: it opens the same confirmation. The
confirmation shows the file's digital signature (signer, and whether it was changed since; checked
with `osslsigncode`, bundled in the Flatpak). A valid signature doesn't mean "safe":
a program run there can change anything in the sim's Windows setup and can usually reach your
personal files too. A program found inside an add-on is never offered to run.
The app itself has no network permission and works offline.
The Flatpak needs permission to start programs outside its sandbox for this
(`--talk-name=org.freedesktop.Flatpak`); it's granted in the manifest.

## Command line

```bash
msfs-mod-manager list                           # list installed liveries
msfs-mod-manager install FILE... [--replace]    # install without opening the window
msfs-mod-manager FILE...                        # open the app and install these
```

## Development

- `msfsmodmanager/core.py`: finding the sim, scanning, detecting, installing, removing.
- `msfsmodmanager/ktx.py`: DDS to KTX2 rewrap.
- `msfsmodmanager/airports.py`: airport codes from scenery BGL files, duplicate airports.
- `msfsmodmanager/app.py` and the `*_tab.py`, `widgets.py`, `dialogs.py`, `installdialog.py`, `sidemenu.py` modules: the GTK4/libadwaita interface.
- `msfs-mod-manager`: the launcher and command line.

Run the tests with `python3 -m unittest discover -s tests`. They need no sim install.

Releases are automatic: pushing a tag such as `v0.6.1` runs the tests, builds and signs the
Flatpak, publishes the update channel on GitHub Pages and attaches the `.flatpak` file to that
tag's release (`.github/workflows/release.yml`).

Bug reports and pull requests are welcome. For a livery that installs wrongly, include a
link to the download.

## How it was made

This app was written with heavy help from an AI coding assistant (Anthropic's Claude):
most of the code, the tests, the Flatpak packaging and this README were generated by it,
then tested and reviewed on a real MSFS 2024 install by the maintainer.

## Licence

MIT, see [LICENSE](LICENSE). Some interface icons come from GNOME's Adwaita icon theme
(CC BY-SA 3.0), see [data/icons/CREDITS.md](data/icons/CREDITS.md).

Microsoft Flight Simulator is a trademark of Microsoft. Fly the Maddog X is a product of
Leonardo Software House. This project isn't affiliated with either.
