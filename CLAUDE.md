# MSFS 24 Mod Manager: notes for Claude

GTK4 + libadwaita app (Python) that manages Microsoft Flight Simulator 2024 add-ons on Linux
(Steam/Proton). Public repo: JonathanClark-AGASD/MSFSModManager. Flatpak ID
`io.github.JonathanClark_AGASD.MSFSModManager`. Plans live in `docs/v0.5-ideas.md`.

## Ground rules (from the maintainer)

- **Ask before every GitHub action**: push, tag, release, workflow run, secrets, Pages or
  repo settings. Each one, every time, unless the user's message plainly asks for it. Local
  work (code, tests, local Flatpak build, local commits) is fine without asking.
- **Never move or delete a tag.** If a release build fails, fix on main and re-run the release
  workflow for the existing tag (`gh workflow run release.yml --ref main -f tag=vX.Y.Z`), or ship
  a new patch version.
- **Commits**: author `JClark <338654851+JonathanClark-AGASD@users.noreply.github.com>`. Never put
  the maintainer's school email anywhere in the repo, commits or GitHub.
- **Flathub**: Claude must not write Flathub manifests or submission PR text, or open/automate a
  submission (Flathub's AI policy). The maintainer does that themself if ever.
- **Don't show the user's Xbox gamertag** (a folder name under the sim's Roaming folder) in the
  UI, docs or screenshots. Find such folders generically (`<Roaming>/*/Content.xml`).
- **Safety model**: the app refuses downloads that contain programs (exe, dll, scripts). Windows
  installers run only when the user picks one and confirms, and only while the sim is closed.
  No DRM/Store workarounds, no downloading add-ons from websites, no cracked add-ons.
- **The app stays offline**: no `--share=network`, no features that need the internet. Opening a
  link in the user's browser is fine.
- **Clean-room**: build from file formats, never by reverse-engineering other managers (e.g.
  Leonardo's Maddog Manager).
- The README and release notes disclose that the code was written with Claude. Keep that.

## Environment

- Claude's shell is an Ubuntu container **without GTK4**. The app runs on the **Bazzite host**:
  prefix host commands with `distrobox-host-exec`. `$HOME` is shared, so paths match.
- The sim (Proton prefix): `~/.local/share/Steam/steamapps/compatdata/2537590/pfx`. Settings folder
  `…/drive_c/users/steamuser/AppData/Roaming/Microsoft Flight Simulator 2024/` holds `exe.xml`,
  `UserCfg.opt` and `Packages/` (`Community`, `Community2024`, `Community-disabled`, `Official2020`,
  `Official2024`, `StreamedPackages`).
- App data: `~/.local/share/msfs-mod-manager/` (settings.json, backups/, names/, pictures/,
  converted/). The sandboxed Flatpak uses `~/.var/app/<ID>/` instead.
- **This is the maintainer's real sim install.** Screenshot runs only look. Never trigger installs,
  removals, conversions or exe.xml changes on it unless the user asked for that change.

## Layout

- `msfs-mod-manager`: launcher and CLI (`list`, `install FILE... [--replace]`).
- `msfsmodmanager/core.py`: finding the sim, scanning, installing, removing, profiles.
- The UI is split into modules (no circular imports; the tabs are mixins that `Window` inherits):
  `app.py` (App, `main`, the `MLM_*` screenshot hooks, `Window` with header, refresh, removal,
  profiles, Preferences, About), `liveries_tab.py`, `aircraft_tab.py`, `storage_tab.py`,
  `addons_tab.py` (add-ons, Side Programs, Store, Conflicts, Health), `select_tab.py` (select mode on the three lists; its
  GTK-free logic is `batch.py`), `sidemenu.py`
  (`_with_side_menu` / `_side_menu`), `widgets.py` (CSS, `THUMBS`, `pill`, `plural`, constants;
  `ROW_THUMB_W/H` change at runtime, so use `widgets.ROW_THUMB_W`), `installdialog.py`
  (InstallDialog, `ask_start_options`), `dialogs.py` (Help, Add Program, Installer, Picture).
  Put new UI in the module of its tab; a new mixin module must not import `app`.
- `sorting.py`: sort orders and install dates (the "New" tag).
- `aircraft.py`, `storage.py`, `store.py` (MSFS Store list), `convert.py` (2020→2024 livery
  converter + Revert), `ktx.py` (DDS→KTX2), `names.py` (rename), `pictures.py`, `companions.py`
  (exe.xml side programs), `installers.py` (Windows installers in the prefix), `help.py`
  (renders `data/help/manual-install.md` and maps error messages to its pages),
  `runlog.py` (keeps the end of a started program's output), `selfupdate.py` (notices a Flatpak
  update and restarts).
- `vr.py` (Launch in VR: WiVRn's state over D-Bus, `Preflight`, the launch option check; no GTK) and
  `vr_dialog.py`. WiVRn's OpenXR runtime file only exists while a headset is connected, and Steam passes
  it on only while the sim starts, so the sim must never be started first.
- `controls.py` (the sim's control layouts: parse, compare, notes, copies; only reads Steam's cloud folder,
  whose `<id>` is the user's account number: never show it), `controls_tab.py`, `controls_dialogs.py`.
- `controllers.py` (live values and tests; `HELPER` is a read-only script run by the host's Python, because
  the sandbox can't open controllers and needs no new permission this way) and `checkup_dialog.py`. Test
  new analysis on made-up curves (`tests/test_controllers.py`).
- `culprit.py` (the search for the add-on that breaks the sim: order, `where(answers)`, moves with undo; no GTK)
  and `trouble_tab.py`. While a search runs, on/off is not the person's own setup: anything that stores or applies it
  must call `search_blocks()` first.
- `history.py` (What Changed: found by comparing the folders at each refresh, so nothing has to report its changes; `because()`
  only adds a reason; no GTK) and `history_dialog.py`.
- `previous.py` (optional: the version an update replaced, in `Packages/.mlm-previous`; `install(replace="keep")`, no GTK) and
  `previous_dialog.py`.
- `simupdate.py` (notices a sim update: the version inside the program file, Steam's app record; only reads, no GTK).
- `throttles.py` (throttle stops of the A32NX and aircraft built on it: `ThrottleConfiguration.ini`, checks, saved
  calibrations; no GTK) and `throttle_dialog.py`. It writes to a real aircraft's file: test with `MLM_ROAMING`.
- `backup.py` (Back Up / Restore: the file format, checks, the undo journal; no GTK) and
  `backup_dialogs.py` (its two dialogs). Anything new the app stores belongs in a backup too:
  add it to `_collect`, `_PATTERNS` and a `_restore_…` step.
- `tests/test_*.py`: unittest, synthetic temp folders, needs no sim. A new test module imports
  `_sandbox` before the app, so tests never write the real settings.
- `io.github.JonathanClark_AGASD.MSFSModManager.yml`: Flatpak manifest.
  `data/…metainfo.xml`: release notes per version (`appstreamcli validate`).

## Tests

```bash
python3 -I -m unittest discover -s tests                                              # container
distrobox-host-exec sh -c 'cd ~/git/msfs-mod-manager && python3 -I -m unittest discover -s tests'
```

CI has **no PyGObject**: tests that need `gi` must carry
`@unittest.skipUnless(__import__("importlib").util.find_spec("gi"), "needs PyGObject")` directly
above their class. Before any release, also run in a venv without gi (the v0.4.0 build failed on
this):

```bash
python3 -m venv --without-pip ~/.cache/mlm-nogi && ~/.cache/mlm-nogi/bin/python -I -m unittest discover -s tests
```

## Screenshots (to check UI work)

The app has a screenshot mode: it opens, waits, saves a PNG and quits. Run on the host:

```bash
distrobox-host-exec env WAYLAND_DISPLAY=wayland-1 XDG_RUNTIME_DIR=/run/user/1000 \
  DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus MLM_SHOT_DELAY_MS=3000 \
  timeout 50 python3 ./msfs-mod-manager --page aircraft --screenshot ~/.cache/mlm-shots/x.png
```

- `--page`: `aircraft`, `all` (Liveries tab), `addons`, `storage`, `maddog` (Liveries filtered
  to the Maddog X), `controls`.
- Hooks (env vars, add before `timeout`): `MLM_THEME=light|dark` (this app only; the desktop's
  theme stays), `MLM_SEARCH=<text>`, `MLM_JUMP=<package>` (jump from
  Storage), `MLM_HELP=<page index>`, `MLM_AIRCRAFT=<folder>` (Liveries menu entry),
  `MLM_VARIANT=MD82|MD83|MD88`, `MLM_ADDON_FILTER=<category>|Programs|Store|Conflicts|Health`,
  `MLM_PICTURE=<registration>`, `MLM_AIRCRAFT_PICTURE=<package>`, `MLM_PICTURE_SIZE=small|medium|large`,
  `MLM_CONTROLS=show|note|compare:<layout file>` or a copy's path, `MLM_CHECKUP=<name part>[=rest|move|buttons|name|button|live]`
  (a real controller, only read; allow 21 s or more for a test), `MLM_THROTTLE=<name part>[=demo|bad|save]`
  (Throttle Stops; set `MLM_ROAMING=<folder>` to a scratch copy holding `WASM/…/work/ThrottleConfiguration.ini`,
  `save` writes to it),
  `MLM_FIND=ask`, or `MLM_FIND=<answers like ynn, or ->` with `MLM_SCRATCH=<scratch Community>` (really moves add-ons;
  `MLM_FLIGHT=<version>` makes it a test flight), `MLM_FIND=flight`, `MLM_UPDATE=<before>><now>|waiting`,
  `MLM_RENAME=<package>`, `MLM_REMOVE_DIALOG=<package>` (dialog only), `MLM_MADDOG_SETTINGS=1`,
  `MLM_PREFS=1`, `MLM_VR=<state from vr.STATES>|missing` (the Launch in VR dialog, starts nothing;
  `MLM_VR_OPTION=1` adds the launch option warning), `MLM_VR_ASK=1` (Headset not connected; don't answer it), `MLM_FAILURE=1|open` (a really failing host program: the Details dialog),
  `MLM_UPDATED=1` (the restart banner), `MLM_CHOOSE_FOLDER=<folder>` (as if picked as Community;
  scratch sims only, an ordinary folder is saved), `MLM_INSTALL=<download>` (installs it, scratch
  sims only; `MLM_INSTALL_HELP=1` then presses its Help button), `MLM_CLEAR_CACHE=1` (the rolling cache confirmation; point `HOME` at a fake Steam
  library whose prefix is a scratch sim to try it there), `MLM_SELECT=<n>|all` (select mode on the shown tab; `MLM_SELECT_ASK=1` also opens the
  removal dialog), `MLM_SIZE=<w>x<h>` (window size), `MLM_SORT=name|size|date` (every tab's sort order, not saved), `MLM_ACTION=<name,…>` (run window
  actions as their shortcuts would: `shortcuts`, `search`, `tab-1`…`tab-5`), `MLM_BACK_UP=1|<file to save>`, `MLM_RESTORE=1|<backup>`
  (with `MLM_RESTORE_NOW=ask|go`; `go` restores, so scratch sims only), `MLM_ADD_PROGRAM=1`, `MLM_PROGRAM_OPTIONS=<exe path>`, `MLM_INSTALL_MENU=1`, `MLM_HISTORY=1|<search words>`, `MLM_PREVIOUS=1|<package>` (the kept versions, or the Go Back question; `go:<package>` goes back, with `MLM_SCRATCH` as above), `MLM_SCROLL_TO=<pixels>`,
  `MLM_KEEP_PROGRAM=<exe name>` (the Keep this program? question; don't answer it),
  `MLM_ADDON_FILTER=Conflicts` (duplicate airports), `MLM_KEEP=<package or Store id>` (Keep This
  One on a conflict: it switches add-ons off, so scratch sims only).
- Popovers (menus) don't show in screenshots. Look at every shot before calling UI work done.
- Inside the Flatpak: `flatpak run --env=MLM_SHOT_DELAY_MS=3000 <ID> --page X --screenshot
  ~/.var/app/<ID>/cache/x.png` (the sandbox can't write `~/.cache`), then move the file.
- Starting Proton programs from a host shell needs `DISPLAY=:0 XAUTHORITY=/run/user/1000/xauth_*`.

## Local Flatpak test build (so the maintainer can try changes)

```bash
ID=io.github.JonathanClark_AGASD.MSFSModManager; C=$HOME/.cache/mlm-flatpak
distrobox-host-exec sh -c "cd ~/git/msfs-mod-manager && flatpak run --env=FLATPAK_USER_DIR=\$HOME/.local/share/flatpak --command=flatpak-builder org.flatpak.Builder --user --force-clean --disable-rofiles-fuse --default-branch=local --repo=$C/localrepo --state-dir=$C/state $C/build $ID.yml > $C/build.log 2>&1; echo build=\$?"
```

- First time: `flatpak remote-add --user --no-gpg-verify msfs-mod-manager-local $C/localrepo`,
  `flatpak install --user -y msfs-mod-manager-local $ID//local`, `flatpak make-current --user $ID local`.
  Later: `flatpak update --user -y $ID//local`. The manifest must live under `$HOME`.
- `flatpak ps` shows whether the app is open; tell the user to restart it after an update.
- After a release: `flatpak update --user --appstream` first (`remote-info` shows the old version
  until then), then `flatpak update --user -y $ID//stable`, `flatpak make-current --user $ID stable`,
  uninstall `$ID//local`, `flatpak remote-delete --user msfs-mod-manager-local`. Then refresh the
  Desktop shortcut (`~/Desktop/$ID.desktop` is a copy of the exported .desktop file and hard-codes
  the branch): copy it again from `~/.local/share/flatpak/exports/share/applications/`.

## Releasing (only with the user's OK)

1. Bump `msfsmodmanager/__init__.py`, add a `<release>` to the metainfo (validate it), update the
   README example tag. The metainfo screenshot links name a tag (now `v0.6.0`): they only load once it
   is pushed, so move them only after retaking screenshots. Run both test setups (with and without gi). Build the local Flatpak and run
   `distrobox-host-exec tools/check-flatpak.sh local` (host programs, their output and the display
   environment inside the sandbox; starts neither Steam nor the sim). Commit.
2. Push main, wait for the Tests workflow to pass on it, then an annotated tag `vX.Y.Z`, then `gh release create vX.Y.Z --prerelease
   --title "vX.Y.Z — early build" --notes-file <notes>` (same structure as earlier releases: New,
   Install / update, new permissions if any, How it was made).
3. `.github/workflows/release.yml` tests, builds and signs the Flatpak, deploys the update channel
   to GitHub Pages and attaches the `.flatpak` to the release. Watch it with `gh run watch`.
   Never print, copy or commit the signing key or its local backup.

## Working efficiently

- One fresh session per feature; plans in `docs/`.
- Delegate routine work to subagents on cheaper models: Haiku for searching code, running tests,
  reading logs and checking screenshots; Sonnet for writing a feature to a settled spec. Keep
  design decisions, UI polish, tricky format work (converter, KTX2) and the final review of diffs
  and screenshots in the main session.
- Subagents start without this conversation: give them file names, the exact behaviour wanted
  and how to verify it, and point them at this file.
