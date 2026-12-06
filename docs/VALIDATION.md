# Validation of the public source release

## v1.1.0 — complete installation from scratch (2026-12-06)

A clone of this repository, with the Xbox 360 packages copied unmodified into `input/` (base XBLA
package, Title Update package and the Garruk's Revenge DLC package) and the 216 runtime captures in
`input/captures/`, built with `build.bat` from a plain `cmd.exe`. Every dependency was downloaded by
`tools/fetch_thirdparty.py`; nothing came from the development tree. The result was compared with
the build tested on the console (November 17).

Toolchain: Windows 11, Visual Studio 2022 Build Tools (its CMake, Ninja and clang 19), devkitPro
(devkitA64, libnx, deko3d, uam), Python 3.9, Git for Windows.

| Check | Result |
|---|---|
| Packages and captures found in `input/` by SHA-256; game and TU extracted | Passed |
| Downloaded plume/uam/imgui/XenosRecomp + overlay, compared with the tree the port was built with | Identical (2751 files) |
| Code generation from the user's XEX/TU | Passed: the 60,313 generated functions are identical to the tested build |
| Menu scripts | Passed: the three Lua wrappers are byte-identical to the tested build |
| Shaders | Passed: 211 of 211; every translated shader and the GLSL package byte-identical to the tested build (early alpha in four, `loopkill` and `do { } while` in the duel-table shaders) |
| Switch NRO compile and link, SD folder and SHA256 manifest | Passed, with the same build options as the tested NRO |
| DLC package copied to the SD folder | Passed: byte-identical |
| Button textures | Drawn by the public tool (geometric drawings); they differ from the file of the tested build |
| Changing name (with ñ/accents), author and icon, then running `build.bat` again | Passed: only the NRO is relinked (about two minutes); UTF-8 name read back in all 16 language entries |
| The author is fixed (2026-12-06): `settings.ini` has no author line and an old `author = ...` line is ignored | Passed: `build.bat` relinked the NRO and every language entry of its NACP reads `Nispero` |
| `build.bat --check --only verify,stage,codegen` with no captures (first step of the capture guide) | Passed; a full `--check` without captures stops and names the first missing one |
| Source audits (`tools/check_clean.py`, `tools/check_includes.py`) | Passed |

The tested build had its shaders built into the NRO; this one puts the same package in
`deko3d_glsl.bin` next to it, which the game reads first. Copying the new folder over an older
installation therefore replaces the older shaders.

Problems found and fixed by this test (all present in v1.0.0): the downloaded XenosRecomp lacked this
port's `do { } while` change, so a build from scratch made duel-table shaders that hang the console
when a duel starts; the `loopkill` GLSL pass and the early alpha test of the tested build were missing;
plus the problems of the earlier Magic releases (FFmpeg fork files, undocumented `--thirdparty`
sources, an MSYS2-only shader tool script, the SDK version taken from this repository's tags, MSYS2
tools picked from `PATH`, garbled accented names in the NRO).

## Known gaps

- This NRO has not been played on hardware; the development build with the same code, shaders and
  menu scripts was.
- The encrypted ZED files still require the 216 runtime captures from a PC run; there is no public
  way to make them from the original packages alone.

## v1.0.0 (2026-11-17)


| Check | Result |
|---|---|
| Python syntax, CLI help and complete dry run | Passed |
| XEX/TU, 13 ZED files, metadata, original Garruk DLC | Installer SHA256 checks passed |
| Runtime capture inputs | 3 normalized Lua chunks, 211 shader containers, 2 textures verified by SHA256 |
| Generated menu wrappers | All three byte-identical to the current development port, including November 17 changes |
| Lua 5.1 checks | Wrapper syntax, enumeration completion, hidden alpha and bounded timeout passed |
| Geometric icon overrides | Two MT15 records, 278568 bytes; no external art sheets read |
| Fresh code generation | 427 files produced; pre-existing unresolved-branch warning noted below |
| Shader pipeline | 211/211 compiled, 0 failures; 100 VS and 111 PS; GLSL optimization checked |
| Asset pack | 17 verified files, approximately 1053 MiB; data checksum checked by rereading |
| Full native Switch build | Compiled and linked with GCC 15.2.0, Ninja, 6 jobs, LTO off |
| NRO metadata and recent hooks | Magic 2015 / Nispero / 1.0.0; Spanish build default and November 13 Lua/life hook strings present |
| Installer SD-folder assembly | Passed: 10 files including one original DLC package; SHA256 manifest written |
| Original-only bootstrap and automatic capture collection | Not implemented for encrypted ZED |
| Fresh PC host-tool/dependency compilation | Not run during preparation; existing compatible host tools and local dependencies reused |
| New package on Nintendo Switch | Not tested; no console delivery performed |

The actual installer was used for input verification, icons, Lua wrappers, shader translation,
pack generation and the Switch configure/build. Source staging and fresh code generation were
prepared separately in an isolated work tree. The shader package was regenerated from user
captures; it was not copied from the previous release cache. The generic existing FNV hashing
DLL was reused while the Switch compiler was running; its C source is included in tools/.

Codegen still reports a branch from `0x825CE01C` to `0x825CDF78` that cannot be resolved.
The same unresolved-call fatal path is already present in the development tree's generated
`mtg15_recomp.158.cpp`; preparation did not introduce or repair it. Compilation is not proof
that this path or a complete match works at runtime.

Known development limits remain: hidden Garruk Expansion entry by request, build-time language selection and fixed Switch glyphs, battlefield line artifacts, and reported exits in some longer PC sessions.
The source release does not claim that the complete player checklist has passed.

Before packaging, make_release_zip.py requires check_clean.py and check_includes.py to pass.
Original ZED/data, runtime captures, generated game C++/Lua, NRO, packs and translated shaders
are excluded from both the tracked source and source ZIP.

Build-time language update also validated: all ten choices (`system` plus nine language codes)
write matching defaults/player templates; partial runs keep the last successful build choice;
a failed build does not overwrite it; mismatched assembly language and invalid CLI values are
rejected. The real NRO was rebuilt with `--language es`, its embedded Spanish default was
checked in the binary, and an assemble-only run without that argument retained Spanish.
Legacy menu preferences no longer choose a controller style or override the default language;
controller glyphs are fixed to Nintendo Switch. No new in-game language menu is required.
