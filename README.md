# mtg15-nx — Magic: The Gathering — Duels of the Planeswalkers 2015 for Nintendo Switch

<!-- magic-series:start -->
## Other Magic / Duels ports for Nintendo Switch

These projects port the Xbox 360 games to Nintendo Switch. Each year needs its own
game files and installation steps. Check the requirements in the linked guide before starting.

| Game | Required original version | Project and installation guide |
|---|---|---|
| Duels of the Planeswalkers (2009) | Xbox 360 + required PC data | [m09-nx](https://github.com/IgnacioLeivaP/m09-nx#start-here) |
| Magic 2012 | Xbox 360 | [m12-nx](https://github.com/IgnacioLeivaP/m12-nx#start-here) |
| Magic 2013 | Xbox 360 | [m13-nx](https://github.com/IgnacioLeivaP/m13-nx#start-here) |
| Magic 2014 | Xbox 360 | [m14-nx](https://github.com/IgnacioLeivaP/m14-nx#start-here) |
| Magic 2015 | Xbox 360 | [m15-nx](https://github.com/IgnacioLeivaP/m15-nx#start-here) |
<!-- magic-series:end -->

Static recompilation of Xbox 360 XBLA title `5841141F`, with Title Update `0.0.6.2`,
built with ReXGlue and Renut/deko3d. The PC translates the game's PowerPC code to C++
and compiles a native Switch NRO.

**Source and installer only. No game, original scripts, texture captures, generated game
code, translated shader cache, data pack, DLC or NRO is distributed.** Supply your own game.

## Start here

In short: install the programs once, put your game files and your PC captures in `input`,
double-click `build.bat`, copy the result to the SD card.

### 1. Install the programs (only once)

Open **PowerShell** and run these lines one by one (or install the same programs by hand):

```powershell
winget install Python.Python.3.12
```

```powershell
winget install Git.Git
```

```powershell
winget install Microsoft.VisualStudio.2022.BuildTools --override "--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --add Microsoft.VisualStudio.Component.VC.Llvm.Clang --includeRecommended"
```

(The Visual Studio Build Tools bring the C++ libraries, CMake, Ninja and clang the build uses.)

Then install **devkitPro** with its [graphical installer](https://github.com/devkitPro/installer/releases)
(the `devkitProUpdater` `.exe`): keep the default folder `C:\devkitPro` and tick
**Switch Development**.

Restart the PC after installing everything. `build.bat` installs the Python packages it needs
and downloads the build dependencies by itself (about 1.5 GB, only the first time).

### 2. Download this project

Download the source ZIP of the latest release (or **Code → Download ZIP**) and extract it to a
**short folder without special letters**, for example `C:\m15-nx` (long paths such as the
Downloads folder can break the compiler).

### 3. Put your game files in `input`

Copy into the `input` folder, **as they are** (whole folders are fine):

| What | File | Needed |
|---|---|---|
| The game (XBLA) | the package `49843AEB801133A0B9C2CC1921F5DFA883516DB858`, about 982 MB | yes |
| Title Update 0.0.6.2 | `tu00000002_00000000`, about 130 MB | yes |
| DLC Garruk's Revenge | the package `DBB7D1492AC2D3C0C285E46E4547CB4D298C13DE58`, about 67 MB | no |
| Your icon for the Homebrew Menu | `icon.png` or `icon.jpg`, any size | no |

Compressed files (`.zip`, `.7z`) must be extracted first. Every file is checked by its
SHA-256; modified copies are rejected. The exact hashes are in
[install/games/mtg15.json](install/games/mtg15.json).

### 4. Add your PC captures in `input\captures`

Magic 2015 keeps its data in encrypted ZED archives that the installer cannot read. The build
also needs files captured from your own copy of the game running on a PC: **3 Lua files,
211 shader containers and 2 converted textures**. Follow the [capture guide](docs/CAPTURES.md):
it builds a PC version of the port from your packages, runs it with dumping turned on and
collects the right files into `input\captures` with `tools/collect_captures.py`, which checks
each one against the hashes in `install/games/mtg15.json`. This is the long, manual part of the
installation: you have to play through enough of the game for every shader to appear.

### 5. Optional: name, icon and language

Open `settings.ini` with Notepad to change the name shown in the Homebrew Menu (the author is always Nispero),
the path of the icon, or the language (`system` uses the console's). You can change them later
and run `build.bat` again: only the NRO is rebuilt, in a few minutes.

### 6. Double-click `build.bat`

It checks the programs, your files and captures, downloads the dependencies the first time and
builds everything. The first build takes a long time (one to several hours, depending on the PC);
leave the window open. If it stops with an error, read the message, fix it and double-click
`build.bat` again: the steps that already finished are not repeated. Everything is also written
to `output\build.log` (attach it if you ask for help).

### 7. Copy to the SD card and play

Copy the `output\switch` folder to the root of the SD card (so the game ends up in
`sdmc:/switch/mtg15-nx/`). When updating, copy over the old files and do not delete the folder on
the SD card: your saves and settings live in it.

Start the game with **title takeover**: hold **R** while you open any installed game, then pick
Magic 2015 in the Homebrew Menu. From the Album it does not get enough memory.

Advanced: `build.bat --check` only checks the programs and files; `--help` lists the other
options. Technical details: [docs/BUILD.md](docs/BUILD.md); what was tested:
[docs/VALIDATION.md](docs/VALIDATION.md).

## Current behavior and known limitations

- The latest menu fixes preserve enumeration but hide its dialog and avoid the white transition hang.
- Online/store/promotional entries are filtered and reward notifications are processed without recursive dialogs.
- The Garruk Expansion carousel entry is deliberately hidden, matching the development port's current configuration.
- Extras contains the local Multiverse galleries. A playable duel was reached in PC testing.
- The optional DLC input is **one** Garruk's Revenge package with 42 extracted files, not 42 DLC packages.
- Switch glyphs are applied through a generated texture-override file. There is no controller-style selector.
  Choose the language with `--language` when building; no in-game language menu is required.
- Some thin horizontal battlefield lines remain. The development notes report exits after about ten minutes
  of play in some PC sessions. A full match and the new package need hardware validation.
- Videos are not deliberately skipped: the inherited 2013 skip hook is disabled. The
  introduction was observed playing in PC development tests; this is not a new Switch video test.
- `mtg15_test_win` and enumeration-skip diagnostics default to false.
- Validation here covers the installer, shader conversion and a compiled private NRO.
  A complete campaign, every DLC, long-session stability and all player-facing functions have
  not been revalidated on Switch with this public build. See the validation record below.

See [docs/VALIDATION.md](docs/VALIDATION.md) for the exact validation performed.

## Layout, credits and licenses

`app/` is the current 2015 port, `sdk/` its runtime fork, `install/` the profile and
capture-based installer, `tools/` build/conversion tools, and `docs/` build/validation notes.
The inactive copied 2013 worker and other games' hot guest-function copies are excluded.
Shared renderer/helper names and upstream attribution are retained.

Own code: GPL-3.0-or-later, Nispero 2026, [LICENSE](LICENSE). The SDK retains BSD-3-Clause
and its third-party notices. Credits and dependency origins: [THIRD_PARTY.md](THIRD_PARTY.md).

This fan project is unaffiliated with Wizards of the Coast, Hasbro, Stainless Games,
Microsoft or Nintendo. Game assets and trademarks belong to their owners. Do not redistribute
runtime captures or the generated installation folder.

