# Building Magic 2015 for Switch

Follow the Windows setup in the [README](../README.md#start-here). Other Xbox 360 years are
linked in the [series index](../README.md#other-magic--duels-ports-for-nintendo-switch). Keep the source and work paths
within 75 characters. A complete run normally uses up to four compile jobs.

## Inputs

| Folder | Contents |
| --- | --- |
| `input/` | Original base game STFS and Title Update 0.0.6.2 STFS, plus optional Garruk's Revenge STFS |
| `input/captures/lua/` | Three original runtime Lua chunks |
| `input/captures/shader/` | 211 original runtime shader containers |
| `input/captures/texture/` | Two original converted texture dumps |

The game profile lists the exact names and SHA-256 fingerprints. The checks also cover
the extracted XEX, XEXP and ZED files. The game stores its data in encrypted ZED archives that
the port's executable can read but this repository cannot decrypt offline, so the captures are
explicit inputs. [CAPTURES.md](CAPTURES.md) explains how to make them: `build.bat --out
output-capture --only verify,stage,codegen` prepares a PC capture build without any capture
(the `verify` step only asks for captures when the selected steps use them), the PC game runs
with dumping turned on, and `tools/collect_captures.py --out input\captures` keeps only the
files whose size and SHA-256 match the profile. The from-scratch traversal of the game needed
to see all 211 shaders is not fully validated.

`settings.ini` controls `name`, `icon` and `language` (the author is always Nispero). Save as UTF-8 for
accents and ñ. Supported languages are `system`, `en`, `es`, `fr`, `de`, `it`, `ja`,
`pt`, `ko`, and `ru`. The installer also accepts `--name`, `--icon`, and
`--language` to override the file.

## Build and resume

Run `build.bat` or use `build.bat --check --offline` to validate your inputs and
programs first. By default the full build fetches ReXGlue SDK v0.10.0 libraries, the
pinned renut-nx sources and overlay, DXC v1.9.2607 and SPIRV-Cross vulkan-sdk-1.3.296.0.
For offline builds, use `--offline` with local dependencies already available. The
installer accepts `--sdk`, `--thirdparty`, `--spirv-cross-source` and optional prebuilt
host tools via `--rexglue`, `--xenos-recomp` and `--deko-tools`.

The overlay (`install/thirdparty_overlay/`) holds the nine files this port changes in renut-nx's
plume, uam and XenosRecomp. Two of them matter for the duel: XenosRecomp turns the Xenos jumps back
of the six duel-table shaders into `do { } while` loops; without that they become a state machine
that hangs the console's GPU as soon as a duel starts.

The shader step also gives the alpha-tested pixel shaders their early alpha test
(`tools/renut_early_alpha.py`, each copy self-checked against the original) and moves the discard
of shaders with a loop to the end of `main()` (`tools/deko3d_glsl_opt.py`, pass `loopkill`), as in
the build tested on the console. The translated shaders go into `deko3d_glsl.bin` next to the NRO.

Advanced users can pass extracted inputs with `--data`, `--xexp`, `--tu` and
`--dlc`, and override the three capture paths with `--lua-dump`, `--shader-dump`
and `--texture-dump`. Use `--list-steps` to see the build stages. Completed stages
are recorded in `output/work/.done/`. See `output/build.log` for commands and errors.
Set `MTG15_MAKE` to the path of native mingw32-make.exe to use it in a fresh work
directory when native Ninja is unavailable.

The result is `output/switch/mtg15-nx/` and a SHA-256 manifest.

## Language and Switch-only controls

Set `language = es` in `settings.ini` (or pass `--language es`) to build Spanish into the NRO. Available codes are `system`, `en`,
`es`, `fr`, `de`, `it`, `ja`, `pt`, `ko`, `ru`. A fresh build defaults to `system`.
Before CMake configuration, the installer updates both staged configuration templates;
CMake embeds them in the NRO. Assembly writes the same language to mtg15.toml.
The stage records the selection in out/build_options.json, so a later assemble-only run
does not reset it. A different language requires rerunning the nro step. Existing legacy
menu preferences do not override the system/build language choice.

The texture override always uses Nintendo Switch glyphs. Xbox/PlayStation selection is
not part of this Switch-specific port.
