# Installing add-ons by hand (MSFS 2024 on Linux)

MSFS 24 Mod Manager does all of this for you. This guide is for when you'd rather do it yourself,
or something doesn't install the way you expect.

Every add-on ends up as one or more **package folders** in MSFS 2024's **Community** folder. A
package folder is one that has a `manifest.json` (and usually a `layout.json`) directly inside it.
Most of installing by hand is finding that folder in a download and putting it in the right place.

## 1. Find your Community folder

For the Steam version of MSFS 2024, the sim runs in a Proton "prefix" (its own little Windows).
The Community folder is inside it:

```
~/.local/share/Steam/steamapps/compatdata/2537590/pfx/drive_c/users/steamuser/AppData/Roaming/Microsoft Flight Simulator 2024/Packages/Community
```

- If MSFS is in another Steam library (a second drive), swap `~/.local/share/Steam` for that
  library's folder, for example `/run/media/you/Games/SteamLibrary`.
- With the Flatpak version of Steam, the start is
  `~/.var/app/com.valvesoftware.Steam/.local/share/Steam`.
- If you moved the sim's packages during setup, the real location is the `InstalledPackagesPath`
  line in `UserCfg.opt`, in the `Microsoft Flight Simulator 2024` folder above. It's written as a
  Windows path: `C:\` is the prefix's `drive_c` folder.
- Start the sim once before installing anything, so the folder exists.
- If you choose a Community folder in MSFS 24 Mod Manager that isn't inside a sim `Packages`
  folder, it asks you to confirm. It refuses your home folder, a whole drive, and Documents,
  Downloads or Desktop themselves.

### Community and Community2024

Since Sim Update 4, MSFS 2024 has a second add-on folder next to Community, in the same
`Packages` folder: **Community2024**.

- **Community** is for add-ons that work in both sims. MSFS 2024 reads it, and so does MSFS 2020
  if it shares the folder.
- **Community2024** is for add-ons made only for MSFS 2024. MSFS 2024 reads it too; MSFS 2020
  ignores it.

Put an add-on in one of the two, not both. If you're not sure, use Community. Some installers put
2024-only add-ons into Community2024 themselves. This app lists both folders and marks add-ons
from Community2024 with a **2024 only** tag. New installs go to Community, and an update to an
add-on that's already in Community2024 stays there.

Windows installers that ask for the Community folder want the Windows form of the same path:

```
C:\users\steamuser\AppData\Roaming\Microsoft Flight Simulator 2024\Packages\Community
```

**Close MSFS before adding or removing add-ons.** It only reads the Community folders when it starts.

## 2. Unpack the download

Downloads come as `.zip`, `.rar` or `.7z`. Unpack them somewhere outside the Community folder
first (your Downloads folder is fine):

- Most file managers (Dolphin, Files) can extract all three: right-click, **Extract**.
- In a terminal: `7z x download.zip` (works for `.zip`, `.rar` and `.7z`).

Then look inside for the folder (or folders) that contain a `manifest.json`. That's what goes into
Community. Leave out readme files, screenshots and the outer "download" folder.

## 3. By type

### Liveries for MSFS 2024 (native)

Inside the package: `SimObjects/Airplanes/<aircraft>/liveries/<name>/…` with a `livery.cfg` and a
`thumbnail` folder.

1. Copy the package folder (the one with `manifest.json`) into Community.
2. That's it. The livery shows up in the aircraft's livery picker next time the sim starts.

### Liveries in the 2020 format

Inside the package: `SimObjects/Airplanes/<name>/aircraft.cfg` and `texture.<something>` folders,
and the `aircraft.cfg` has `[FLTSIM.0]` and a `base_container` line pointing at the aircraft.

- These usually still work in MSFS 2024 for aircraft that are themselves in the 2020 format:
  copy the package folder into Community.
- **Aircraft in the 2024 format** (Fly the Maddog X, the Tu-154M and others) only load liveries in
  the 2024 format. 2020-format liveries for them need converting (folder layout, `livery.cfg`,
  KTX2 textures, thumbnails). MSFS 24 Mod Manager offers **Convert (Beta)** for these and keeps the
  original so you can revert; by hand, follow the aircraft maker's livery guide. For the Maddog,
  that's Leonardo's livery
  documentation for the 2024 version.

### Liveries without a `layout.json`

Some downloads, mostly older or hand-made ones, have a `manifest.json` but no `layout.json`, or a
`layout.json` that doesn't list every file. MSFS ignores files that aren't listed, so the livery
looks wrong or doesn't appear.

- Regenerate it with a layout generator (MSFSLayoutGenerator and similar tools: drop
  `layout.json` on them). Several are Windows programs; they run fine through Proton or Wine.
- MSFS 24 Mod Manager writes the `layout.json` itself when it installs a livery.

### Aircraft

Inside the package: `SimObjects/Airplanes/<name>/` with `aircraft.cfg`, `model`, `panel`, `sound`
and more. Often several gigabytes.

1. Copy the package folder into Community. Some aircraft come as two or more packages (for
   example the aircraft and a separate "core" or "liveries" package): copy all of them.
2. Paid aircraft often come only as a Windows installer: see **Windows installers** below.
3. When updating, delete the old package folder first instead of copying over it, unless the
   developer says otherwise. Leftover files from an old version can break the new one.

### Scenery and airports

Inside the package: a `scenery` folder (and often `ContentInfo`).

1. Copy the package folder into Community.
2. Keep only one copy of each airport (see below).

### Duplicate airports

Two add-ons for the same airport, or a Community add-on for an airport you also have from the
MSFS Store, are the usual cause of GSX and scenery trouble: missing or doubled buildings,
taxiways floating or sunk into the ground, gates GSX can't find. MSFS loads every copy, and they
fight over the same ground. This happens easily with a freeware and a payware version of the
same airport, or an old version left next to a new one with a different folder name.

Keep one copy of each airport on. MSFS 24 Mod Manager reads the airport codes (ICAO) from each
scenery add-on and lists duplicates under **Add-ons → Conflicts**; **Keep This One** switches the
other copies off. A copy from the MSFS Store can only be switched off in the sim's Content
Manager.

### Toolbar panels, utilities and mods

Inside the package: usually `html_ui`, sometimes texture or sound replacements.

1. Copy the package folder into Community.
2. Mods that replace the sim's own files (textures, sounds, effects) can stop working after a sim
   update. If something looks wrong after an update, try without them first.

### Scripts and programs inside a download

Some add-on downloads carry a small script (a `.bat`, say) or a program next to the add-on itself. The
app lists them and offers **Install Without Them**: they are left out of the installed copy and
never run, and your download is not changed. The add-on's `layout.json` is rebuilt without them. From
the command line, `install` refuses such a download unless you add `--skip-scripts`. A program found
inside an add-on is never offered to run. To run an installer on purpose, use **Run Windows Installer…**
or drop the `.exe` or `.msi` on the window.

If a livery's aircraft isn't installed (or is switched off), the app says so before installing and
offers **Install Anyway**. It uses the same check as Add-ons → Health, and can't always tell: some
aircraft are streamed by the sim, so the message says "couldn't find", not "you don't have".

### Checks before running an installer

The confirmation shows the file's digital signature: who signed it, and whether it was changed
afterwards. The name counts as verified only when the signature and its certificate chain were
checked against the code signing authorities Microsoft's trusted root program lists (the list that
comes with the `osslsigncode` checker). A genuine file can still show as "isn't trusted here" if its
authority isn't on that list. Whether a certificate was later cancelled isn't checked, because that
needs the internet. "Not signed" is common for small programs. A signature tells
you who made a program, not that it is harmless, and a program run through Proton can usually reach
your personal files, not just the sim's.

The app has no internet access, so it can't look the file up for you. If you're unsure about a
program, check it on a site such as virustotal.com in your browser before you run it.

### Windows installers (`.exe`, `.msi`)

Navigraph, FSUIPC, many paid aircraft (PMDG, Fenix, iniBuilds) and some scenery come as Windows
installers. Run them inside the sim's own prefix, so they find MSFS and install where it expects:

```bash
protontricks-launch --appid 2537590 ~/Downloads/Setup.exe
```

- `protontricks` is in most distributions' repositories and on Flathub
  (`com.github.Matoking.protontricks`; there, use
  `flatpak run --command=protontricks-launch com.github.Matoking.protontricks --appid 2537590 Setup.exe`).
  The Flatpak may need access to the installer's folder: `flatpak override --user
  --filesystem=~/Downloads com.github.Matoking.protontricks`.
- For an `.msi`: `protontricks-launch --appid 2537590 msiexec /i ~/Downloads/Setup.msi`.
- If the installer asks where MSFS 2024's Community folder is, give it the Windows path from
  section 1.
- Close MSFS first.
- Only run installers you trust: they can change anything in the sim's Windows prefix.

MSFS 24 Mod Manager does the same thing from the arrow next to **Install…** → **Run Windows
Installer…** (and picks protontricks or the sim's Proton for you).

### Programs that need no installing

Some programs (MSFS Pop Out Panel Manager, for one) have no installer: the `.exe` you download is the
whole program. If one runs through **Run Windows Installer…** and installs nothing, the app asks
whether to keep it. **Keep and Add** moves it to the sim's Windows setup, in
`C:\users\steamuser\AppData\Local\Programs`, and lists it under **Add-ons → Side Programs**, where
**Launch** starts it. It doesn't start with MSFS until you switch it on.

### Add-ons with a companion program

Some add-ons install a Windows program that runs *alongside* the sim (FSUIPC, Navigraph Simlink,
SayIntentions, GSX's Couatl). Those programs must run in the same prefix while MSFS is running:

- Many add themselves to `exe.xml` in the `Microsoft Flight Simulator 2024` folder from section 1,
  and the sim starts them with itself. That usually works under Proton too.
- Otherwise, start them yourself after the sim is running:
  `protontricks-launch --appid 2537590 "<path to the program>.exe"`. The Flatpak version of protontricks
  can't do this: it's walled off from the running sim, so the program opens but never finds MSFS.
- MSFS 24 Mod Manager shows that list under **Add-ons → Side Programs**: switch programs on or
  off, add one, set its start options, or **Launch** it right away. A program that connects to the sim
  must be launched while MSFS is running (or be switched on, so MSFS starts it): one that was opened
  before the sim can't see it, so close it and launch it again. Electron apps (Navigraph Hub)
  usually need `--no-sandbox --disable-gpu` under Proton. A Linux program such as an AppImage can be
  listed too. MSFS can't start it, so use **Launch**, or switch it on and start the sim with
  **Launch MSFS** in the top bar (its menu starts with a profile). Keep the app open until the sim runs.
- VR with WiVRn: connect the headset before MSFS starts, or the sim can't switch to VR until you restart
  it. **Launch in VR…** in the **Launch MSFS** menu keeps to that order: it opens WiVRn, waits for the
  headset, then starts the sim. In the cockpit, Ctrl+Tab switches to VR. Starting MSFS from Steam itself
  skips these checks.
- If Launch MSFS, a side program or a Windows installer fails, the message has a **Details** section
  with the exit code and the last of what the program printed, and a **Copy** button for asking for
  help. Your home folder is shown as `~`.

## 4. Switching off and removing

- **Switch off:** move the package folder out of Community, for example into a
  `Community-disabled` folder next to it (MSFS 24 Mod Manager uses that same folder). Move it back
  to switch it on.
- **Remove:** delete the package folder. Add-ons installed with a Windows installer may also have
  an uninstaller: run it the same way as the installer (`protontricks-launch --appid 2537590 …`).

**Several at once:** in MSFS 24 Mod Manager, press **Select** on the Aircraft, Liveries or Add-ons
tab, tick what you want (**Select All** ticks what the search and side menu are showing), then
**Switch On**, **Switch Off** or **Remove…**. One **Undo** covers the lot. A livery pack is one tick;
a single livery inside a pack can be removed but not switched. Press Escape to leave.

**Sort and "New":** the list under **Select** sorts a tab by name, size (largest first) or date
added (newest first), and each tab remembers its choice. Grouping stays as it is. An add-on the app
installed is tagged **New** for 7 days. For anything you copied in yourself, "date added" is the
folder's date when the app first saw it.

**Keyboard:** **Ctrl+F** searches the tab you're on, **Ctrl+O** opens Install and **Ctrl+1** to
**Ctrl+6** switch tabs. **Ctrl+?** (or Menu → Keyboard Shortcuts) lists them all.

**Going back to the previous version:** when an install would replace an add-on, tick **Keep the old
version** and the app sets it aside instead of trashing it. The add-on then gets a **Go Back** arrow.
Going back swaps the two, so you can return to the newer one the same way. It works only while MSFS
is closed.

- It's off unless you tick it, because a kept version takes as much space as the add-on. To have the
  box start ticked, use Menu → Preferences.
- There's never more than one per add-on: a newer one replaces it.
- The Storage tab lists them all under **Previous Versions**, to go back to or remove.
- They wait in `.mlm-previous`, a hidden folder next to Community, and aren't put in backups.
- Aircraft that come as a Windows installer replace their own files, so nothing can be kept for them.

**Clear the rolling cache:** on the Storage tab, **Clear Rolling Cache** deletes the sim's
`ROLLINGCACHE.CCC` to free the space. It only works while MSFS is closed and can't be undone. MSFS
makes the file again and streams more at first. The button only appears when the file is in the
sim's usual settings folder.

### Back up before a reinstall

**Menu → Back Up…** in MSFS 24 Mod Manager saves its settings, profiles, renames, pictures and the
originals of converted liveries in one file, with the sim's `exe.xml` and the Maddog X settings. It
doesn't save the add-ons, only a list of them, so keep your downloads.

After a reinstall: start the sim once, close it, install your add-ons, then use **Menu → Restore…**.
Names and pictures go back into the add-ons that are installed; the summary lists the ones that
aren't. **Undo** puts everything back as it was, right away or later from the same menu entry.
**Cancel** while it runs leaves everything as it was, and so does running out of disk space. If even
putting things back fails, free some space and use **Undo**.

**After an update:** if the app was open while its Flatpak was updated, a bar offers **Restart**.

## Troubleshooting

When MSFS crashes, freezes or loads forever, the **Troubleshooting** tab helps to find out why.

### Find the add-on that breaks the sim

The app switches your add-ons off and brings them back in parts, while you say whether the sim works. With
30 add-ons that takes about 5 to 9 starts of MSFS, with 130 about 6 to 10. Nothing is deleted.

1. Does the problem only happen in one aircraft or at one airport? Tick it under **Keep on during the search**.
2. Close MSFS and press **Start the Search…**. For the first check everything is off.
3. Start MSFS, do what usually breaks it, close MSFS, and press **It Works** or **Still Broken**.
4. Repeat until the app names the add-on. Then leave it off, or put everything back.

- If MSFS offers **Safe Mode**, choose Normal Mode. Safe Mode leaves all add-ons out, so the check says nothing.
- You can close the app, or the computer, in between. The search goes on where it was.
- **Take Back** undoes a wrong answer. **Stop and Put Everything Back** ends the search at any time.
- An aircraft always comes on before its liveries and mods, so nothing is tested without what it needs.
- Backups and profiles wait until the search is over, because the add-ons aren't in their usual state.
- Add-ons from the Marketplace aren't part of it. Switch those in the sim, under My Library.

### After a sim update

An MSFS update can break add-ons. The app notices when the sim's version changes, and shows a banner. A
**Test Flight** under **Troubleshooting** then takes two starts of MSFS:

1. With all add-ons off. If this breaks, it's the update or the sim itself, not your add-ons.
2. With all add-ons back on. If this works, you're done. If not, the app goes on to find the add-on.

- When Steam has an update waiting, the tab says so. Start the test flight first, and MSFS updates with all
  add-ons off, as its update notes often advise.
- Already flown and all is well? Press **All Fine** and the notice goes away.

### What changed

**What Changed** (in the menu, and under **Troubleshooting**) lists what was installed, updated, removed
or switched on or off, day by day, with the sim's own updates in between. Useful when the sim worked on
Tuesday and doesn't today.

- It compares your add-on folders each time the app reads them, so it also sees what a Windows installer
  or a file manager did. Those changes show up when the app next starts, with the time it last looked.
- Something you undo within two minutes isn't listed, and neither is the switching during a search for
  the add-on that breaks the sim.
- Click an add-on to go to it. Search for a name, or for words such as "switched off".
- The history stays on this PC and is part of **Back Up…**.

## Controls and controllers

The **Controls** tab shows your control layouts and can check a controller for faults.

### Control layouts

The **Controls** tab lists the control layouts MSFS has saved, by controller. The app only reads them:
choosing and editing a layout is still done in the sim, under Settings → Controls.

- Click a layout to see what each lever, button or key does.
- The pencil adds a **note**, such as "PMDG 737, brakes on 1 and 12", and marks the aircraft you use the
  layout for. That aircraft then shows it on the **Aircraft** tab. It's a reminder only.
- The list button compares it with another layout.
- **Copies → Save a Copy of All Layouts…** keeps them all in one file, with your notes.
  **Compare with a Copy…** shows what changed since. The app can't put a layout back into the sim yet.

MSFS saves a change when you leave its settings or close it. Press Refresh to see it here.

### Throttle stops (A32NX)

The FlyByWire A32NX, and aircraft built on it, keep one throttle calibration for all your throttles.
**Controls → Throttle Stops** sets it from the real levers, with the sim closed:

1. Choose the controller and the lever for each engine. Move one to see its number change.
2. Put all levers in a stop, let go, and press **Set**. Repeat for every stop.
3. Move the levers again: below the stops you see which one each lever is in. Press **Save**.

Every stop gets some width, and stops can't overlap. A stop without width makes full reverse snap back to
idle. The calibration from before is always kept, and **Use** switches between saved ones, such as one for
each throttle. The aircraft reads it the next time it loads.

- In MSFS, leave the levers without a dead zone or a sensitivity curve, or the stops won't match.
- If a lever works backwards in the aircraft, switch on **Reverse Axis** for it in MSFS.
- If the aircraft isn't listed, load it once and press Save and Apply on the flyPad's throttle calibration page.

### Checking a controller

**Controls → Check a Controller…** shows every axis and button live, and has three tests:

- **Hands Off:** does a stick rest in the middle, and does the reading keep still?
- **Move One Control:** does it reach both ends without jumps, and does another control move along with it?
- **Buttons:** does one press ever count as two?

Each result says what was measured and what that may point to. It can't see inside the controller, so
treat the cause as a hint. **Save Result** keeps it, to compare before and after a repair.

- The pencil next to an axis gives it your own name, such as "Mini-stick up/down". Click a button's
  number to name that button. New results use the names.
- A stick should rest at about 50%. A lever or pedal can rest anywhere.
- A small fault can be hidden with a **dead zone** in the sim's settings for that axis. The size the app
  suggests is a starting point.
- If one lever drags another control along, try leaving that lever where the other one rests at 50%, and
  clear the lever's own bindings in the sim.
- MSFS may count buttons and axes in another order than Linux does.

## 5. If it doesn't show up

MSFS 24 Mod Manager can look for the common causes for you: **Add-ons → Health Check** lists
packages one folder too deep, missing or outdated `layout.json` files, liveries whose aircraft
isn't installed (or is switched off), liveries without their `livery.cfg` or that replace parts of
the aircraft, empty or stray folders in Community and Community2024, and
leftover work files from the app. Most have a **Fix** button (close the sim first). By hand:

1. The package folder must be **directly** in Community: `Community/<package>/manifest.json`,
   not `Community/<download>/<package>/manifest.json`.
2. Check `layout.json` (see above).
3. Liveries need the matching aircraft installed, and the right format (2020 or 2024) for it.
4. The sim reads Community only at start: restart it.
5. Look in the sim's **Content Manager** for the add-on. If it's listed but doesn't work, the
   problem is usually inside the add-on; if it isn't listed, it's the folder layout.
