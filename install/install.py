#!/usr/bin/env python3
"""Installer for the Nintendo Switch port of a Magic: The Gathering - Duels of the Planeswalkers game.

You bring your own, legally bought game files; this script checks them, generates everything that is made from them
(the recompiled game code, the shaders, the button icons, the patched menu script, the data pack) and builds the folder
you copy to the SD card.

    python install/install.py --game mtg15 --xex default.xex --xexp default.xexp --data <game folder> /
        --dlc <folder with the DLC packages> --out <output folder>

Nothing of the game is part of this repository: the files are checked against the SHA-256 table of every game
(install/games/<id>.json), copied to a staging folder, and only read from there afterwards.

    --dry-run          list the selected steps without building
    --only a,b         run only these steps        --skip a,b     run everything but these
    --stage DIR        staging folder (default: <out>/work)
    --jobs N           parallel compile jobs for the NRO
    --list-steps       the step names and what each one does

Python 3.9+, Pillow, numpy, CMake, Ninja, devkitPro and LLVM clang
for the builds; the tool check at the start says what is missing and how to install it.
"""
import argparse
import re
import hashlib
import json
import os
import shutil
import subprocess
import sys
import pathlib
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TOOLS = os.path.join(REPO, "tools")
sys.path.insert(0, TOOLS)
GAMES = os.path.join(HERE, "games")

STEP_HELP = [
    ("verify", "check the SHA-256 of the game files you give it"),
    ("stage", "copy the game files to the staging folder and mount them for the build"),
    ("icons", "generate Switch texture overrides from your own converted texture dumps"),
    ("lua", "generate the three current Lua wrappers from your own runtime dumps"),
    ("pack", "pack the game folder into game_root.nxpack + game_root.nxidx"),
    ("codegen", "build the ReXGlue code generator and translate default.xex to C++"),
    ("shaders", "make deko3d_glsl.bin and Renut's shader cache from the game's shaders"),
    ("nro", "compile mtg15.nro for the Switch"),
    ("assemble", "build the SD card folder and print what to copy"),
]


STEP_TOOLS = {
    'verify': (), 'stage': (), 'lua': (), 'pack': ('clang', 'msvc'), 'assemble': (),
    'icons': ('pillow',),
    'codegen': ('cmake', 'ninja', 'clang', 'msvc'),
    'shaders': ('cmake', 'ninja', 'clang', 'msvc', 'devkitpro'),
    'nro': ('cmake', 'ninja', 'devkitpro'),
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)
        n = n / 1024.0


def is_msys(path):
    normalized = (path or "").replace("\\", "/").lower().rstrip("/") + "/"
    return "/msys2/" in normalized or "/msys64/" in normalized


def read_settings(path):
    """settings.ini: `key = value` lines; `;` or `#` start a comment."""
    values = {}
    if not os.path.isfile(path):
        return values
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.strip()
            if not line or line[0] in ";#[" or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip().lower()] = value
    return values




def lock_output(folder):
    """Keep two launches from changing the same work and SD folders at once."""
    os.makedirs(folder, exist_ok=True)
    handle = open(os.path.join(folder, ".build.lock"), "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        handle.close()
        raise RuntimeError("cannot lock %s. Check whether another build is using it (%s)." % (folder, e)) from e
    return handle


class Tee:
    """Writes what the installer prints to the console and to output/build.log."""

    def __init__(self, stream, path):
        self.stream = stream
        self.log = open(path, "a", buffering=1, encoding="utf-8", errors="replace")

    def write(self, text):
        try:
            self.stream.write(text)
        except UnicodeEncodeError:
            encoding = getattr(self.stream, "encoding", None) or "ascii"
            self.stream.write(text.encode(encoding, "replace").decode(encoding, "replace"))
        self.log.write(text)

    def flush(self):
        self.stream.flush()
        self.log.flush()


class Installer:
    def __init__(self, args):
        self.args = args
        self.dry = args.dry_run
        self.repo = REPO
        self.sdk = os.path.abspath(args.sdk or os.path.join(REPO, "sdk"))
        self.root = os.path.abspath(args.stage or os.path.join(args.out, "work"))
        if os.name == "nt" and max(len(REPO), len(self.root), len(os.path.abspath(args.out))) > 75:
            raise ValueError("Use a shorter folder path (75 characters or fewer).")
        self.thirdparty = os.path.abspath(args.thirdparty or os.path.join(REPO, "deps", "app-thirdparty"))
        self.spirv_cross = os.path.abspath(args.spirv_cross_source or os.path.join(REPO, "deps", "SPIRV-Cross"))
        with open(os.path.join(GAMES, args.game + ".json"), encoding="utf-8") as fh:
            self.game = json.load(fh)
        self.out = os.path.abspath(args.out)
        self.stage_dir = self.root
        self.gamedata = os.path.join(self.stage_dir, "assets", "game_root")
        self.sd = os.path.join(self.out, "switch", self.game["sdcard_folder"])
        self.missing = {}

    # --- plumbing ------------------------------------------------------------------------------------------------
    def say(self, msg):
        print(msg)

    def step(self, msg):
        print("")
        print("== " + msg)

    def run(self, cmd, cwd=None, env=None, what=None, host=False):
        printable = " ".join(cmd)
        if what:
            self.say("   " + what)
        self.say("   > " + printable)
        if self.dry:
            return 0
        full_env = dict(self.host_env if host else os.environ)
        if env:
            full_env.update(env)
        full_env["CMAKE_BUILD_PARALLEL_LEVEL"] = str(self.args.jobs)
        with subprocess.Popen(cmd, cwd=cwd or self.root, env=full_env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace") as proc:
            for line in proc.stdout:
                print(line, end="", flush=True)
            code = proc.wait()
        if code:
            raise RuntimeError("command failed (exit %d): %s" % (code, printable))
        return code

    def path(self, key):
        return os.path.join(self.root, self.game["sources"][key])

    def ask_missing(self, needed):
        missing = [self.missing[k] for k in needed if k in self.missing]
        if not missing:
            return
        print('')
        print('These tools are missing:')
        for line in missing:
            print('  - ' + line)
        print('')
        print('Install them and run this again. Each step only needs the tools it uses, so --only')
        print('verify works without them, and --dry-run lists the selected steps.')
        if not self.dry:
            sys.exit(2)

    # --- 1. verify -------------------------------------------------------------------------------------------
    def find_one(self, name, where):
        for folder in where:
            if not folder:
                continue
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate):
                return candidate
        return None

    def check_file(self, path, spec, label):
        if path is None:
            return None, "%s: not found" % label
        if not os.path.isfile(path):
            return None, "%s: %s does not exist" % (label, path)
        size = os.path.getsize(path)
        if size != spec["size"]:
            return path, chr(10).join([
                "%s: %s is %d bytes, expected %d" % (label, os.path.basename(path), size, spec["size"]),
                "     That is not the file this port was made from: check you picked the right one, or that",
                "     the copy finished."])
        digest = sha256(path)
        if digest != spec["sha256"]:
            return path, chr(10).join([
                "%s: %s has SHA-256 %s, expected %s" % (label, os.path.basename(path), digest, spec["sha256"]),
                "     A patched or modified copy will not work: use the untouched file."])
        self.say("   ok  %-22s %10s  %s" % (os.path.basename(path), human(size), digest[:16] + "..."))
        return path, None

    def prepare_packages(self):
        import stfs_extract

        a = self.args
        if not any((a.data, a.xex, a.xexp, a.tu)):
            found = {}
            specs = {key: self.game[key + "_package"] for key in ("base", "tu")}
            if self.game["dlc_packages"]:
                specs["dlc"] = self.game["dlc_packages"][0]
            for folder, dirs, files in os.walk(a.input):
                dirs[:] = sorted(d for d in dirs if d != "captures")
                for name in sorted(files):
                    path = os.path.join(folder, name)
                    for kind, spec in specs.items():
                        if kind not in found and os.path.getsize(path) == spec["size"]:
                            if sha256(path) == spec["sha256"]:
                                found[kind] = path
            for kind in ("base", "tu"):
                if kind not in found:
                    raise ValueError("Missing the original %s package in %s (expected SHA-256 %s)"
                                     % (kind, a.input, specs[kind]["sha256"]))
            for kind in ("base", "tu"):
                target = pathlib.Path(self.root, "extracted", kind)
                marker = target / ".package"
                digest = specs[kind]["sha256"]
                if not marker.is_file() or marker.read_text().strip() != digest:
                    temporary = target.with_name(kind + "-" + uuid.uuid4().hex)
                    stfs_extract.extract(found[kind], temporary, log=self.say)
                    (temporary / ".package").write_text(digest + "\n")
                    if target.exists():
                        target.rename(target.with_name(kind + "-previous-" + uuid.uuid4().hex))
                    temporary.rename(target)
                if kind == "base":
                    a.data = str(target)
                else:
                    a.tu = str(target)
                    a.xexp = str(target / self.game["requires"]["xexp"]["name"])
            if "dlc" in found and not a.dlc:
                a.detected_dlc = (specs["dlc"], found["dlc"])
                self.say("   verified optional DLC: " + specs["dlc"]["label"])

    def do_deps(self, steps):
        if self.args.offline:
            return
        parts = []
        if not self.args.sdk and ("nro" in steps or ("codegen" in steps and not self.args.rexglue)):
            parts.append("sdk")
        if "stage" in steps and not self.args.thirdparty:
            parts.append("app")
        if "shaders" in steps and not self.args.spirv_cross_source and not self.args.deko_tools:
            parts.append("spirv")
        if parts:
            self.run([sys.executable, "-I", "-B", "-u", os.path.join(TOOLS, "fetch_thirdparty.py"), *parts],
                     cwd=self.repo)

    def do_verify(self):
        self.step("verify the game files")
        problems = []
        a = self.args
        data_dir = os.path.abspath(a.data) if a.data else None
        if data_dir and not os.path.isdir(data_dir):
            sys.exit("--data is not a folder: %s" % data_dir)
        tu_dirs = [os.path.abspath(a.tu) if a.tu else None,
                   os.path.dirname(os.path.abspath(a.xexp)) if a.xexp else None,
                   data_dir]
        xex = os.path.abspath(a.xex) if a.xex else self.find_one(self.game["requires"]["xex"]["name"], [data_dir])
        xexp = os.path.abspath(a.xexp) if a.xexp else None
        if xexp is None:
            problems.append("default.xexp: pass it with --xexp (it comes from the Title Update package)")
        self.xex, err = self.check_file(xex, self.game["requires"]["xex"], "default.xex")
        if err:
            problems.append(err)
        self.xexp, err = self.check_file(xexp, self.game["requires"]["xexp"], "default.xexp (Title Update 0.0.6.2)")
        if err:
            problems.append(err)
        self.data_files = {}
        for spec in self.game["data_files"]:
            found = self.find_one(spec["name"], [data_dir] + tu_dirs)
            path, err = self.check_file(found, spec, spec["name"])
            if err:
                problems.append(err)
            else:
                self.data_files[spec["name"]] = path
        self.dlc = [a.detected_dlc] if hasattr(a, "detected_dlc") else []
        if a.dlc:
            dlc_dir = os.path.abspath(a.dlc)
            if not os.path.isdir(dlc_dir):
                sys.exit("--dlc is not a folder: %s" % dlc_dir)
            by_hash = {}
            for base, _, files in os.walk(dlc_dir):
                for name in files:
                    p = os.path.join(base, name)
                    if self.dry:
                        by_hash[name] = p
                        continue
                    if os.path.getsize(p) in [d["size"] for d in self.game["dlc_packages"]]:
                        by_hash[sha256(p)] = p
            for spec in self.game["dlc_packages"]:
                p = None
                if self.dry:
                    p = by_hash.get(spec["package"])
                else:
                    p = by_hash.get(spec["sha256"])
                if p is None:
                    problems.append("DLC %d (%s): no package with SHA-256 %s under %s"
                                    % (spec["id"], spec["label"], spec["sha256"][:16] + "...", dlc_dir))
                    continue
                self.say("   ok  %-22s %10s  %s" % ("DLC %d %s" % (spec["id"], spec["label"]), human(spec["size"]),
                                                   spec["sha256"][:16] + "..."))
                self.dlc.append((spec, p))
        elif not self.dlc:
            self.say("   (no --dlc: the folder will have no downloadable content)")
        if problems:
            print("")
            print("The game files do not match:")
            for p in problems:
                print("  * " + p)
            sys.exit(3)
        if getattr(self, "need_captures", True):
            self.verify_captures()
        else:
            # verify,stage,codegen for the PC capture build (docs/CAPTURES.md): no capture is needed yet.
            self.capture_inputs = {"lua": {}, "shader": {}, "texture": {}}
            self.say("   captures not needed for these steps")
        self.say("   all files match")
        return True

    # --- 2. stage ------------------------------------------------------------------------------------------------
    def do_stage(self):
        self.step("stage the game files in " + self.stage_dir)
        data_dir = os.path.abspath(self.args.data) if self.args.data else None
        self.say("   game data:  " + self.gamedata)
        if self.dry:
            self.say("   (would copy the game folder and the verified files there)")
            return
        os.makedirs(self.gamedata, exist_ok=True)
        for folder in ("app", "tools"):
            source = os.path.join(self.repo, folder)
            target = os.path.join(self.root, folder)
            shutil.copytree(source, target, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", ".git"))
        dependencies = self.thirdparty
        if not dependencies or not os.path.isdir(dependencies):
            raise ValueError("--thirdparty must contain plume, uam, imgui and reblue-XenosRecomp")
        for folder in ("plume", "uam", "imgui", "reblue-XenosRecomp"):
            if not os.path.isdir(os.path.join(dependencies, folder)):
                raise ValueError("Missing --thirdparty dependency: " + folder)
        dxc = os.path.join(dependencies, "reblue-XenosRecomp", "thirdparty", "dxc-bin", "bin", "x64", "dxc.exe")
        if os.name == "nt" and not os.path.isfile(dxc):
            raise ValueError("--thirdparty is missing XenosRecomp's DXC package: " + dxc)
        shutil.copytree(dependencies, os.path.join(self.root, "app", "thirdparty"), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git", ".fetched"))
        if data_dir:
            for name in self.game.get("optional_data", []):
                source = os.path.join(data_dir, name)
                if os.path.isdir(source):
                    shutil.copytree(source, os.path.join(self.gamedata, name), dirs_exist_ok=True)
                elif os.path.isfile(source):
                    shutil.copy2(source, os.path.join(self.gamedata, name))
        shutil.copy2(self.xex, os.path.join(self.gamedata, self.game["requires"]["xex"]["name"]))
        shutil.copy2(self.xexp, os.path.join(self.gamedata, self.game["requires"]["xexp"]["name"]))
        for name, path in self.data_files.items():
            dst = os.path.join(self.gamedata, name)
            if os.path.abspath(path) != os.path.abspath(dst):
                shutil.copy2(path, dst)
        # The manifest reads this work tree directly; the repository is never mounted or modified.

    # --- 3. icons ------------------------------------------------------------------------------------------------
    def verify_captures(self):
        self.capture_inputs = {}
        for category, argument in (("lua", self.args.lua_dump), ("shader", self.args.shader_dump), ("texture", self.args.texture_dump)):
            inputs = {}
            if argument:
                for entry in self.game[category + "_captures"]:
                    name = entry.get("name", entry.get("file"))
                    path = os.path.join(os.path.abspath(argument), name)
                    if not os.path.isfile(path):
                        raise ValueError("Missing " + category + " capture: " + name)
                    with open(path, "rb") as stream: data = stream.read()
                    if category == "lua":
                        sys.path.insert(0, os.path.join(self.repo, "install"))
                        import menus
                        data = menus.normalize(data)
                    if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
                        raise ValueError("Capture does not match this build: " + name)
                    inputs[name] = path
                self.say("   verified %d %s captures" % (len(inputs), category))
            self.capture_inputs[category] = inputs


    def do_icons(self):
        self.step("Switch button textures from your own converted texture captures")
        if not self.args.texture_dump:
            raise ValueError("--texture-dump is required for Switch button icons")
        self.run([sys.executable, os.path.join(self.root, "tools", "iconos15.py"),
                  "--source", os.path.abspath(self.args.texture_dump),
                  "--out", os.path.join(self.root, "out", "mtg15_texturas.bin")])


    def do_lua(self):
        self.step("menu wrappers from your own decrypted Lua captures")
        if not self.args.lua_dump:
            raise ValueError("--lua-dump is required: encrypted ZED archives cannot be patched offline")
        if self.dry:
            self.say("   would generate the three current menu wrappers")
            return
        sys.path.insert(0, os.path.join(self.repo, "install"))
        import menus
        destination = os.path.join(self.sd, "lua")
        os.makedirs(destination, exist_ok=True)
        for entry in self.game["lua_captures"]:
            name = entry["module"]
            with open(self.capture_inputs["lua"][entry["file"]], "rb") as stream:
                output = menus.build(name, stream.read())
            with open(os.path.join(destination, name + ".lua"), "wb") as stream: stream.write(output)
            self.say("   generated " + name)


    def do_pack(self):
        self.step("data pack (game_root.nxpack + .nxidx)")
        out_dir = self.path("asset_pack_dir")
        self.run([sys.executable, os.path.join(self.root, "tools", "build_asset_pack.py"), self.gamedata,
                  "--out-dir", out_dir, "--verify"],
                 what="one file the console keeps open instead of thousands of small ones", host=True)
        if not self.dry:
            os.makedirs(self.sd, exist_ok=True)
            base = os.path.join(out_dir, os.path.basename(self.gamedata))
            for ext in (".nxpack", ".nxidx"):
                shutil.copy2(base + ext, os.path.join(self.sd, "game_root" + ext))

    # --- 6. codegen ----------------------------------------------------------------------------------------------
    def do_codegen(self):
        self.step("recompiled game code (ReXGlue code generator)")
        needed = ("FFmpeg", "sdl3", "glslang", "fmt", "tomlplusplus", "spirv-tools")
        missing = [name for name in needed if not os.path.isdir(os.path.join(self.sdk, "thirdparty", name))]
        if missing and not self.dry and not self.args.rexglue:
            sys.exit("SDK dependencies missing: " + ", ".join(missing) +
                     ". Run tools/fetch_thirdparty.py before installing.")
        host = self.path("host_build_dir")
        py = sys.executable
        cmd = [self.cmake, "-S", self.sdk, "-B", host, "-G", self.generator,
               "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_C_COMPILER=" + self.clang,
               "-DCMAKE_CXX_COMPILER=" + self.clang_pp,
               "-DCMAKE_C_FLAGS=-march=x86-64-v2", "-DCMAKE_CXX_FLAGS=-march=x86-64-v2",
               "-DCMAKE_MAKE_PROGRAM=" + self.build_program, "-DPython3_EXECUTABLE=" + py, "-DPYTHON_EXECUTABLE=" + py,
               "-DREXGLUE_OUTPUT_ROOT=" + os.path.join(self.root, "out", "sdk")]
        if self.args.rexglue:
            rexglue = os.path.abspath(self.args.rexglue)
        else:
            self.run(cmd, what="configure the code generator (host build)", host=True)
            self.run([self.cmake, "--build", host, "--target", "rexglue", "-j", str(self.args.jobs)], what="build rexglue", host=True)
            sdk_output = os.path.join(self.root, "out", "sdk")
            if self.args.sdk and not os.path.isdir(sdk_output):
                sdk_output = os.path.join(self.sdk, "out")
            rexglue = self.find_rexglue(sdk_output)
        app = os.path.join(self.root, "app")
        env = {"REX_MAX_JUMP_TABLE_ENTRIES": "4096",
               "REXGLUE_DUMP_IMAGE": os.path.join(self.root, "out", "default_image.bin")}
        self.run([rexglue, "codegen", os.path.basename(self.game["sources"]["manifest"])], cwd=app, env=env,
                 what="default.xex -> C++ (app/generated)", host=True)
        if not self.dry:
            with open(os.path.join(self.path("generated_dir"), "codegen_profile.txt"), "w") as fh:
                fh.write("optimised")
        self.rexglue = rexglue

    def find_rexglue(self, host):
        best = None
        for base, _, files in os.walk(host):
            for name in files:
                if name in ("rexglue.exe", "rexglue", "rexgluerd.exe", "rexgluerd"):
                    p = os.path.join(base, name)
                    if best is None or os.path.getmtime(p) > os.path.getmtime(best):
                        best = p
        if best is None and not self.dry:
            sys.exit("the code generator was not built (no rexglue under %s)" % host)
        return best or os.path.join(host, "rexglue")

    # --- 7. shaders ----------------------------------------------------------------------------------------------
    def build_shader_tools(self):
        """SPIRV-Cross (built here with the same compiler) and uam (devkitPro's) for the deko3d shader chain."""
        tools = os.path.join(self.root, "out", "deko3d_tools")
        spirv_exe = os.path.join(tools, "spirv-cross-build", "spirv-cross.exe")
        uam_exe = os.path.join(tools, "uam-build", "uam.exe")
        if not os.path.isfile(os.path.join(self.spirv_cross, "CMakeLists.txt")) and not self.dry:
            self.fail("SPIRV-Cross is missing (%s): run without --offline or pass --spirv-cross-source" % self.spirv_cross)
        build = os.path.join(tools, "spirv-cross-build")
        self.run([self.cmake, "-S", self.spirv_cross, "-B", build] + ["-G", self.generator, "-DCMAKE_MAKE_PROGRAM=" + self.build_program,
                  "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_C_COMPILER=" + self.clang,
                  "-DCMAKE_CXX_COMPILER=" + self.clang_pp] +
                 ["-DSPIRV_CROSS_ENABLE_TESTS=OFF", "-DSPIRV_CROSS_SHARED=OFF", "-DSPIRV_CROSS_ENABLE_C_API=OFF",
                  "-DSPIRV_CROSS_CLI=ON"], what="configure SPIRV-Cross", host=True)
        self.run([self.cmake, "--build", build, "--target", "spirv-cross", "-j", str(self.args.jobs)],
                 what="build SPIRV-Cross", host=True)
        if not self.dry:
            if not os.path.isfile(spirv_exe):
                self.fail("SPIRV-Cross did not build: no " + spirv_exe)
            os.makedirs(os.path.dirname(uam_exe), exist_ok=True)
            shutil.copy2(self.uam, uam_exe)
        self.run([uam_exe, "--version"], what="uam (devkitPro's deko3d shader compiler)", host=True)

    def do_shaders(self):
        self.step("translate the user's captured shader containers")
        if not self.args.shader_dump:
            raise ValueError("--shader-dump is required for encrypted ZED game shaders")
        py = sys.executable
        dump = self.path("renut_dump")
        if not self.dry:
            os.makedirs(dump, exist_ok=True)
            for name, path in self.capture_inputs["shader"].items(): shutil.copy2(path, os.path.join(dump, name))
        pc = self.path("pc_build_dir")
        shader_source = os.path.join(self.root, "app", "thirdparty", "reblue-XenosRecomp")
        xenos = self.args.xenos_recomp
        if not xenos:
            xenos_build = os.path.join(pc, "xenos_recomp", "build")
            self.run([self.cmake, "-S", shader_source, "-B", xenos_build, "-G", self.generator,
                      "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_C_COMPILER=" + self.clang,
                      "-DCMAKE_CXX_COMPILER=" + self.clang_pp, "-DCMAKE_MAKE_PROGRAM=" + self.build_program,
                      "-DCMAKE_C_FLAGS=-march=x86-64-v2", "-DCMAKE_CXX_FLAGS=-march=x86-64-v2",
                      "-DXENOS_RECOMP_RENUT=ON", "-DXENOS_RECOMP_DXIL=" + ("ON" if os.name == "nt" else "OFF")],
                     what="configure XenosRecomp", host=True)
            self.run([self.cmake, "--build", xenos_build, "--target", "XenosRecomp", "-j", str(self.args.jobs)],
                     what="build XenosRecomp", host=True)
            xenos = os.path.join(xenos_build, "XenosRecomp", "XenosRecomp.exe")
        if self.args.deko_tools:
            if not self.dry:
                for folder, executable in (("spirv-cross-build", "spirv-cross.exe"), ("uam-build", "uam.exe")):
                    source = os.path.join(os.path.abspath(self.args.deko_tools), folder)
                    target = os.path.join(self.root, "out", "deko3d_tools", folder)
                    os.makedirs(target, exist_ok=True)
                    shutil.copy2(os.path.join(source, executable), os.path.join(target, executable))
                    for name in os.listdir(source):
                        if name.lower().endswith(".dll"): shutil.copy2(os.path.join(source, name), os.path.join(target, name))
        else:
            self.build_shader_tools()
        spirv = os.path.join(self.path("shader_dir"), "spirv")
        cache_dir = os.path.join(pc, "renut_gpu")
        if not self.dry: os.makedirs(cache_dir, exist_ok=True)
        common = os.path.join(shader_source, "XenosRecomp", "shader_common.h")
        # Early alpha, as in the build tested on the console (gpu.cmake, BANJO_RENUT_EARLY_ALPHA): a first run writes
        # the pixel shaders' HLSL, tools/renut_early_alpha.py gives the alpha-tested ones an early alpha test (each
        # copy self-checked against the original), and the run below translates them (BANJO_HLSL_OVERRIDE).
        early = os.path.join(cache_dir, "early_alpha_hlsl")
        if not self.dry:
            if os.path.isdir(early):
                shutil.rmtree(early)
            os.makedirs(early)
        self.run([os.path.abspath(xenos), dump, os.path.join(cache_dir, "early_alpha_pass1.cpp"), common, early],
                 env={"BANJO_HLSL_DUMP_ONLY": "1"}, what="the pixel shaders' HLSL for the early alpha pass", host=True)
        self.run([py, os.path.join(self.root, "tools", "renut_early_alpha.py"), early, "--jobs", "1"],
                 what="early alpha copies", host=True)
        self.run([os.path.abspath(xenos), dump, os.path.join(cache_dir, "shader_cache.cpp"), common],
                 env={"BANJO_DEKO3D_SPIRV_DIR": spirv, "BANJO_HLSL_OVERRIDE": early}, host=True)
        self.run([py, os.path.join(self.root, "tools", "deko3d_shaders.py"), "--spirv", spirv,
                  "--out", self.path("shader_dir"), "--jobs", str(self.args.jobs)])
        glsl = os.path.join(self.path("shader_dir"), "glsl_opt")
        self.run([py, os.path.join(self.root, "tools", "deko3d_glsl_opt.py"),
                  "--in", os.path.join(self.path("shader_dir"), "glsl"), "--out", glsl, "--check"])
        self.run([py, os.path.join(self.root, "tools", "renut_switch_shader_cache.py"), "--pc", pc])
        self.run([py, os.path.join(self.root, "tools", "renut_release_shaders.py"), "--glsl", glsl])


    def selected_language(self, packaging=False):
        options_file = os.path.join(self.root, "out", "build_options.json")
        recorded = None
        if os.path.isfile(options_file):
            with open(options_file, encoding="utf-8") as stream:
                recorded = json.load(stream)["language"]
        requested = self.args.language
        if packaging and requested is not None and requested != (recorded or "system"):
            raise ValueError("Language differs from the built NRO; run the nro step with --language " + requested)
        return requested if requested is not None else (recorded or "system")

    def prepare_language(self):
        language = self.selected_language()
        value = "" if language == "system" else language
        self.say("   build language: " + language + "; controller glyphs: Nintendo Switch")
        if self.dry:
            return language
        for name in ("mtg15_switch_defaults.toml", "mtg15_switch.toml"):
            path = os.path.join(self.root, "app", name)
            with open(path, encoding="utf-8") as stream:
                text = stream.read()
            setting = 'mtg15_language = "' + value + '"'
            if re.search(r"(?m)^mtg15_language\s*=", text):
                text = re.sub(r"(?m)^mtg15_language\s*=.*$", setting, text)
            else:
                text += chr(10) + setting + chr(10)
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(text)
        return language

    def record_build_language(self, language):
        os.makedirs(os.path.join(self.root, "out"), exist_ok=True)
        with open(os.path.join(self.root, "out", "build_options.json"), "w", encoding="utf-8") as stream:
            json.dump({"language": language, "button_style": "switch"}, stream, indent=2)


    def fail(self, message):
        raise ValueError(message)

    def write_nacp_title(self, nro, name, author):
        """Writes name and author into every language entry of the NRO's NACP as UTF-8, which is what the Homebrew
        Menu reads. (The command line of the build tools on Windows is not UTF-8, so letters like n-tilde or accents
        would come out garbled.)"""
        import struct
        with open(nro, "r+b") as fh:
            data = fh.read()
            size = struct.unpack_from("<I", data, 0x18)[0]
            if data[size:size + 4] != b"ASET":
                self.fail("the NRO has no asset section: " + nro)
            nacp_off, nacp_size = struct.unpack_from("<QQ", data, size + 0x18)
            if nacp_size < 0x3000:
                self.fail("the NRO has no NACP: " + nro)
            raw_name = name.encode("utf-8")[:0x1FF].decode("utf-8", "ignore").encode("utf-8")
            raw_author = author.encode("utf-8")[:0xFF].decode("utf-8", "ignore").encode("utf-8")
            for lang in range(16):
                entry = size + nacp_off + lang * 0x300
                fh.seek(entry)
                fh.write(raw_name + b"\0" * (0x200 - len(raw_name)))
                fh.write(raw_author + b"\0" * (0x100 - len(raw_author)))

    def do_nro(self):
        icon_path = pathlib.Path(self.root, "out", "icon.jpg")
        if not self.dry and self.args.icon:
            from PIL import Image, ImageOps

            icon_path.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(self.args.icon) as source:
                ImageOps.fit(source.convert("RGB"), (256, 256)).save(icon_path)
        elif not self.dry and icon_path.exists():
            icon_path.rename(icon_path.with_name("icon-previous-" + uuid.uuid4().hex + ".jpg"))

        self.step("the NRO (devkitA64, " + self.generator + ")")
        language = self.prepare_language()
        build = self.path("build_dir")
        defines = ["-DMTG15_NATIVE_RENDERER=OFF", "-DMTG15_RENUT_RENDERER=ON", "-DMTG15_RENUT_PORT_SHADERS=OFF",
                   "-DMTG15_RENUT_RELEASE_SHADERS=OFF", "-DMTG15_SWITCH_LTO=OFF", "-DMTG15_PGO=",
                   "-DREXSDK_DIR=" + self.sdk,
                   "-DREXGLUE_OUTPUT_ROOT=" + os.path.join(self.root, "out", "sdk"),
                   "-DREXGLUE_SWITCH_NVK_SDK=" + (self.nvk or "")]
        cmd = [self.cmake, "-S", os.path.join(self.root, "app"), "-B", build, "-G", self.generator,
               "-DCMAKE_BUILD_TYPE=Release",
               "-DCMAKE_TOOLCHAIN_FILE=" + os.path.join(self.root, "tools", "switch", "cmake",
                                                         "switch-devkitA64.cmake"),
               "-DCMAKE_MAKE_PROGRAM=" + self.build_program,
               "-DPython3_EXECUTABLE=" + sys.executable, "-DPYTHON_EXECUTABLE=" + sys.executable] + defines
        self.run(cmd, what="configure for the console")
        self.run([self.cmake, "--build", build, "-j", str(self.args.jobs)], what="compile mtg15.nro")
        if not self.dry:
            self.write_nacp_title(os.path.join(build, self.game["nro"]), self.args.name, self.args.author)
            self.record_build_language(language)

    # --- 9. assemble ---------------------------------------------------------------------------------------------
    def do_assemble(self):
        language = self.selected_language(packaging=True)
        self.step("the SD card folder: " + self.sd)
        nro = os.path.join(self.path("build_dir"), self.game["nro"])
        if not self.dry:
            os.makedirs(self.sd, exist_ok=True)
            shutil.copy2(nro, os.path.join(self.sd, self.game["nro"]))
            glsl = os.path.join(self.path("renut_release"), "sd", "deko3d_glsl.bin")
            if os.path.isfile(glsl):
                shutil.copy2(glsl, os.path.join(self.sd, "deko3d_glsl.bin"))
            else:
                sys.exit("Required shader package is missing: " + glsl)
            texture_file = os.path.join(self.root, "out", "mtg15_texturas.bin")
            if not os.path.isfile(texture_file): sys.exit("Switch button overrides are missing")
            shutil.copy2(texture_file, os.path.join(self.sd, "mtg15_texturas.bin"))
            cfg = self.game["switch_config"]
            lines = ["# " + self.game["title"] + " for the Nintendo Switch: your options.",
                     "# Written by the installer; the game also writes this file at its first start when it is missing.",
                     ""]
            keys = dict(cfg["keys"])
            keys["mtg15_language"] = "" if language == "system" else language
            for key, value in keys.items():
                if isinstance(value, bool):
                    lines.append("%s = %s" % (key, "true" if value else "false"))
                elif isinstance(value, str):
                    lines.append('%s = "%s"' % (key, value))
                else:
                    lines.append("%s = %s" % (key, value))
            with open(os.path.join(self.sd, cfg["toml"]), "w", encoding="utf-8") as fh:
                fh.write(chr(10).join(lines) + chr(10))
            dlc_dir = os.path.join(self.sd, "dlc")
            if not self.dlc and os.path.isdir(dlc_dir):
                os.rename(dlc_dir, os.path.join(self.root, "dlc-previous-" + uuid.uuid4().hex))
            if self.dlc:
                dlc_dir = os.path.join(self.sd, "dlc")
                os.makedirs(dlc_dir, exist_ok=True)
                for spec, path in self.dlc:
                    shutil.copy2(path, os.path.join(dlc_dir, spec["package"]))
        if not self.dry:
            manifest = os.path.join(self.out, "switch", "SHA256_mtg15-nx.txt")
            with open(manifest, "w", encoding="ascii") as stream:
                for base, dirs, files in os.walk(self.sd):
                    dirs.sort()
                    for name in sorted(files):
                        file_path = os.path.join(base, name)
                        rel = os.path.relpath(file_path, self.sd).replace(os.sep, "/")
                        stream.write(sha256(file_path) + " *./" + rel + chr(10))
        self.show_sd_folder()

    def show_sd_folder(self):
        self.say("")
        self.say("Copy this folder to the SD card:  sdmc:/switch/" + self.game["sdcard_folder"] + "/")
        self.say("")
        if os.path.isdir(self.sd):
            total = 0
            for base, dirs, files in os.walk(self.sd):
                rel = os.path.relpath(base, self.sd).replace(os.sep, "/")
                if rel == ".":
                    rel = ""
                for name in sorted(files):
                    p = os.path.join(base, name)
                    size = os.path.getsize(p)
                    total += size
                    self.say("   %-42s %10s" % ((rel + "/" if rel else "") + name, human(size)))
            self.say("")
            self.say("   %-42s %10s" % ("total", human(total)))
        self.say("")
        self.say("Launch it with a title takeover (hold R on a installed game and open the Homebrew Menu) or a")
        self.say("forwarder: from the Album applet it does not get enough memory. Copy the files over the ones on")
        self.say("the card, do not delete the folder: your settings and saved games live in it.")

    # --- toolchain -----------------------------------------------------------------------------------------------
    def vs_installs(self):
        vswhere = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                               "Microsoft Visual Studio", "Installer", "vswhere.exe")
        if not os.path.isfile(vswhere):
            return []
        try:
            out = subprocess.run([vswhere, "-all", "-products", "*", "-sort", "-requires",
                                  "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                                  "-property", "installationPath"], capture_output=True, text=True).stdout
        except OSError:
            return []
        return [line.strip() for line in out.splitlines() if line.strip()]

    def load_vs_environment(self, installs):
        """The environment of a Visual Studio x64 developer prompt (INCLUDE, LIB, PATH): the PC-side builds need
        the Windows headers and libraries, which clang only finds reliably there."""
        self.host_env = dict(os.environ)
        for vs in installs:
            vcvars = os.path.join(vs, "VC", "Auxiliary", "Build", "vcvars64.bat")
            if not os.path.isfile(vcvars):
                continue
            try:
                out = subprocess.run('cmd /s /c ""%s" >nul 2>&1 && set"' % vcvars, capture_output=True,
                                     text=True, errors="replace", shell=False).stdout
            except OSError:
                continue
            env = {}
            for line in out.splitlines():
                if "=" in line and not line.startswith("="):
                    key, value = line.split("=", 1)
                    env[key] = value
            if env.get("INCLUDE") and env.get("LIB"):
                self.host_env = env
                self.vs_dir = vs
                return True
        return False

    def clang_version(self, clang):
        """The major version, or None if it is not a usable clang: on Windows it must target the Visual Studio
        libraries (official LLVM or Visual Studio's own clang), not MinGW."""
        try:
            out = subprocess.run([clang, "--version"], capture_output=True, text=True).stdout
        except OSError:
            return None
        m = re.search(r"clang version (\d+)", out)
        target = re.search(r"Target:\s*(\S+)", out)
        if os.name == "nt" and target and "msvc" not in target.group(1):
            return None
        return int(m.group(1)) if m else None

    def find_toolchain(self):
        env = os.environ.get
        vs = self.vs_installs() if os.name == "nt" else []
        self.vs_dir = None
        if not (os.name == "nt" and self.load_vs_environment(vs)):
            self.host_env = dict(os.environ)
        vs_cmake = [os.path.join(v, "Common7", "IDE", "CommonExtensions", "Microsoft", "CMake") for v in vs]

        def first(candidates):
            for c in candidates:
                if c and os.path.isfile(c) and not is_msys(c):
                    return c
            return None

        exe = ".exe" if os.name == "nt" else ""
        native_path = os.pathsep.join(folder for folder in env("PATH", "").split(os.pathsep)
                                      if not is_msys(folder))
        self.cmake = first([env("CMAKE"), shutil.which("cmake", path=native_path)] +
                           [os.path.join(c, "CMake", "bin", "cmake.exe") for c in vs_cmake] +
                           [r"C:\Program Files\CMake\bin\cmake.exe"])
        self.ninja = first([env("NINJA"), shutil.which("ninja", path=native_path)] +
                           [os.path.join(c, "Ninja", "ninja.exe") for c in vs_cmake])
        make_override = env("MTG15_MAKE")
        self.generator = "MinGW Makefiles" if make_override else "Ninja"
        self.build_program = (first([shutil.which(make_override)]) if make_override else self.ninja)
        clang_dirs = [None, r"C:\Program Files\LLVM\bin"] + [os.path.join(v, "VC", "Tools", "Llvm", "x64", "bin")
                                                             for v in vs]
        self.clang = self.clang_pp = None
        for d in clang_dirs:
            if d is None:
                c, cpp = env("MTG15_CLANG") or shutil.which("clang"), env("MTG15_CLANGXX") or shutil.which("clang++")
            else:
                c, cpp = os.path.join(d, "clang" + exe), os.path.join(d, "clang++" + exe)
            if first([c]) and first([cpp]) and (self.clang_version(c) or 0) >= 18:
                self.clang, self.clang_pp = c, cpp
                break
        self.git = shutil.which("git")
        self.nvk = self.args.nvk_sdk or env("MTG15_NVK_SDK") or ""
        # devkitPro's installer sets DEVKITPRO to its MSYS path (/opt/devkitpro), which CMake on Windows cannot
        # use (and Git Bash turns into a path under Git's folder): take the first candidate that really has it.
        candidates = [env("DEVKITPRO"), "C:/devkitPro", "/opt/devkitpro"]
        if os.name == "nt":
            candidates = [c for c in candidates if c and not c.startswith("/")]
        devkit = "C:/devkitPro"
        for c in candidates:
            if c and os.path.isdir(os.path.join(c, "devkitA64")):
                devkit = c.replace("\\", "/")
                break
        self.devkitpro = devkit
        if os.path.isdir(devkit):
            os.environ["DEVKITPRO"] = devkit
        if self.clang:
            # tools/build_asset_pack.py compiles its hash helper in the Visual Studio environment.
            self.host_env["MTG15_CLANG"] = self.clang
        self.uam = os.path.join(devkit, "tools", "bin", "uam" + exe)
        # PC-side builds: the chosen CMake, Ninja and clang first, and no MSYS2 folder (devkitPro's MSYS2 puts its
        # own ninja/cmake/sh on the PATH, and subprojects that look them up there break).
        key = next((k for k in self.host_env if k.upper() == "PATH"), "PATH")
        parts = [p for p in self.host_env.get(key, "").split(os.pathsep)
                 if p and not is_msys(p)]
        first_dirs = [os.path.dirname(x) for x in (self.build_program, self.cmake, self.clang) if x]
        self.host_env[key] = os.pathsep.join(first_dirs + parts)

        if sys.version_info < (3, 8):
            self.missing["python"] = "Python 3.8 or newer (this is %d.%d)" % sys.version_info[:2]
        if not self.git and not self.args.offline:
            self.missing["git"] = "git"
        if not self.vs_dir and os.name == "nt" and not (env("INCLUDE") and env("LIB")):
            self.missing["msvc"] = "Visual Studio Build Tools with the C++ workload"
        if not self.cmake:
            self.missing["cmake"] = "CMake (not the one of MSYS2/devkitPro)"
        if not self.build_program:
            self.missing["ninja"] = ("MTG15_MAKE must point to native mingw32-make.exe" if make_override
                                     else "Ninja (not the one of MSYS2/devkitPro)")
        if not self.clang:
            self.missing["clang"] = "LLVM clang 18 or newer"
        gcc = os.path.join(devkit, "devkitA64", "bin", "aarch64-none-elf-gcc" + exe)
        parts = [gcc, os.path.join(devkit, "libnx", "lib", "libnx.a"),
                 os.path.join(devkit, "libnx", "lib", "libdeko3d.a"), self.uam,
                 os.path.join(devkit, "tools", "bin", "elf2nro" + exe)]
        if not all(os.path.isfile(p) for p in parts):
            self.missing["devkitpro"] = ("devkitPro with devkitA64, libnx, deko3d and uam (found: %s)"
                                         % (devkit if os.path.isdir(devkit) else "nothing"))
        try:
            import PIL  # noqa: F401
            import numpy  # noqa: F401
            import xxhash  # noqa: F401
            import zstandard  # noqa: F401
        except ImportError:
            self.missing["pillow"] = "the Python packages Pillow, numpy, xxhash and zstandard"

    def show_toolchain(self):
        for label, value in (("vs", self.vs_dir), ("cmake", self.cmake), (self.generator, self.build_program), ("clang", self.clang),
                             ("git", self.git), ("devkitPro", self.devkitpro), ("python", sys.executable)):
            self.say("   %-10s %s" % (label, value or "(missing)"))


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="install.py", description="Build the Nintendo Switch folder of a Magic Duels port from your own game "
                                      "files. Nothing of the game is part of this repository.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example: python install/install.py --game mtg15 --xex default.xex --xexp default.xexp "
               "--data <game folder> --dlc <DLC folder> --out out")
    ap.add_argument("--game", default="mtg15", help="which game (install/games/<game>.json); mtg15")
    ap.add_argument("--xex", help="your default.xex")
    ap.add_argument("--xexp", help="the Title Update's default.xexp")
    ap.add_argument("--data", help="folder with the extracted base game and chosen TU ZED files")
    ap.add_argument("--tu", help="folder with the Title Update's UPDATE_DATA_001.ZED, if it is not with --data")
    ap.add_argument("--dlc", help="folder with the DLC packages (optional; searched recursively)")
    ap.add_argument("--out", default=os.path.join(REPO, "output"), help="output folder (default: output/)")
    ap.add_argument("--stage", help="staging folder for the game files (default: <out>/work)")
    ap.add_argument("--sdk", help="SDK source tree (default: sdk/ in this repository)")
    ap.add_argument("--thirdparty", help="folder containing plume, uam, imgui and reblue-XenosRecomp")
    ap.add_argument("--icon", help="your NRO icon; converted to 256x256 JPEG locally")
    ap.add_argument("--spirv-cross-source", help="SPIRV-Cross sources for the host shader tools")
    ap.add_argument("--lua-dump", help="decrypted Lua dumps from your own PC run")
    ap.add_argument("--shader-dump", help="shader containers captured from your own PC run")
    ap.add_argument("--texture-dump", help="the two original converted texture captures")
    ap.add_argument("--rexglue", help="optional existing host code generator")
    ap.add_argument("--xenos-recomp", help="optional existing XenosRecomp.exe")
    ap.add_argument("--deko-tools", help="optional existing deko3d_tools directory")
    ap.add_argument("--language", choices=("system", "en", "es", "fr", "de", "it", "ja", "pt", "ko", "ru"),
                    default=None, help="language baked into the NRO: system (default), en, es, fr, de, it, ja, pt, ko, ru; reuses the staged choice for partial runs unless settings.ini specifies a language")
    ap.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 4), help="parallel compile jobs (default: up to 4)")
    ap.add_argument("--dry-run", action="store_true", help="list the selected steps without building")
    ap.add_argument("--only", help="run only these steps (comma separated)")
    ap.add_argument("--skip", help="run every step but these")
    ap.add_argument("--list-steps", action="store_true", help="print the steps and exit")
    ap.add_argument("--input", default=os.path.join(REPO, "input"))
    ap.add_argument("--settings", default=os.path.join(REPO, "settings.ini"))
    ap.add_argument("--name")
    ap.add_argument("--author")
    ap.add_argument("--nvk-sdk")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--offline", action="store_true", help="use installed dependencies without fetching")
    ap.add_argument("--redo", help="re-run these steps (comma separated, or all)")
    args = ap.parse_args(argv)

    if args.jobs < 1:
        ap.error("--jobs must be at least 1")
    if args.list_steps:
        print("Steps of this installer:")
        for name, text in STEP_HELP:
            print("  %-10s %s" % (name, text))
        return 0
    if not os.path.isfile(os.path.join(GAMES, args.game + ".json")):
        ap.error("no install/games/%s.json (the games this installer knows)" % args.game)

    try:
        settings = read_settings(args.settings)
        args.name = args.name or settings.get("name") or "Magic 2015"
        args.author = args.author or settings.get("author") or "Nispero"
        if args.language is None and settings.get("language"):
            args.language = settings["language"]
            if args.language not in ("system", "en", "es", "fr", "de", "it", "ja", "pt", "ko", "ru"):
                raise ValueError("Invalid language in settings.ini: " + args.language)
        if not args.icon and settings.get("icon"):
            args.icon = os.path.join(os.path.dirname(os.path.abspath(args.settings)), settings["icon"])
        if not args.icon:
            args.icon = next((os.path.join(args.input, name) for name in ("icon.png", "icon.jpg")
                             if os.path.isfile(os.path.join(args.input, name))), None)
        if args.icon and not os.path.isfile(args.icon):
            raise ValueError("Icon does not exist: " + args.icon)
        for category in ("lua", "shader", "texture"):
            capture = category + "_dump"
            if not getattr(args, capture):
                setattr(args, capture, os.path.join(args.input, "captures", category))
        inst = Installer(args)
        if args.dry_run:
            return run_install(inst)
        os.makedirs(inst.out, exist_ok=True)
        previous = sys.stdout
        previous_error = sys.stderr
        lock = lock_output(inst.root)
        logger = Tee(previous, os.path.join(inst.out, "build.log"))
        try:
            sys.stdout = sys.stderr = logger
            try:
                return run_install(inst)
            except (ValueError, RuntimeError, OSError, SystemExit) as exc:
                print("Build stopped:", exc)
                return 1
        finally:
            sys.stdout = previous
            sys.stderr = previous_error
            logger.flush()
            logger.log.close()
            lock.close()
    except (ValueError, RuntimeError, OSError) as exc:
        print("Build stopped:", exc, file=sys.stderr)
        return 1


def run_install(inst):
    args = inst.args
    inst.find_toolchain()
    print(inst.game['title'] + ' -> ' + inst.sd)
    if args.dry_run:
        print('(dry run: nothing is written)')

    steps = [name for name, _ in STEP_HELP]
    if args.only:
        wanted = [s.strip() for s in args.only.split(',') if s.strip()]
        steps = [s for s in steps if s in wanted]
    if args.skip:
        skip = [s.strip() for s in args.skip.split(',') if s.strip()]
        steps = [s for s in steps if s not in skip]
    names = {name for name, _ in STEP_HELP}
    for selection in (args.only, args.skip, args.redo):
        if selection:
            unknown = {name.strip() for name in selection.split(",")} - names - {"all"}
            if unknown:
                raise ValueError("Unknown steps: " + ", ".join(sorted(unknown)))
    needed = ["python"] + sorted({tool for name in steps for tool in STEP_TOOLS.get(name, ())})
    if not args.offline and not args.only:
        needed.append("git")
    inst.show_toolchain()
    inst.ask_missing(needed)
    if args.dry_run:
        for name in steps:
            inst.say("   would run: " + name)
        return 0
    inst.dlc = []
    if args.check or set(steps).intersection(("verify", "stage", "icons", "lua", "shaders", "assemble")):
        inst.prepare_packages()
        inst.need_captures = bool(set(steps).intersection(("icons", "lua", "shaders")))
        inst.do_verify()
    if args.check:
        print("Programs, original packages and captures verified." if inst.need_captures
              else "Programs and original packages verified (these steps need no captures).")
        return 0
    steps = [name for name in steps if name != "verify"]
    inst.do_deps(steps)
    markers = pathlib.Path(inst.root, ".done")
    markers.mkdir(parents=True, exist_ok=True)
    redo = set((args.redo or "").split(","))
    metadata = (args.language, args.name, args.author, sha256(args.icon) if args.icon else None)
    inputs = tuple(dlc["sha256"] for dlc, _ in inst.dlc)
    recipe = hashlib.sha256()
    for folder in ("app", "tools", "install", "sdk"):
        for base, dirs, files in os.walk(os.path.join(REPO, folder)):
            dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git", "thirdparty"))
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                path = os.path.join(base, name)
                recipe.update(os.path.relpath(path, REPO).encode("utf-8"))
                recipe.update(sha256(path).encode("ascii"))
    identity = (recipe.hexdigest(), inst.out, inst.sdk, inst.thirdparty, inst.spirv_cross, inst.generator,
                inst.build_program, inst.clang, inst.nvk, args.rexglue, args.xenos_recomp, args.deko_tools)
    force = False
    for name in steps:
        marker = markers / name
        stamp = repr((identity, metadata if name in ("nro", "assemble") else None,
                      inputs if name == "assemble" else None))
        force = force or name in redo or "all" in redo
        if not force and marker.is_file() and marker.read_text(encoding="utf-8") == stamp:
            inst.say("   already finished: " + name)
            continue
        if marker.exists():
            marker.rename(marker.with_name(name + "-previous-" + uuid.uuid4().hex))
        getattr(inst, "do_" + name)()
        force = True
        temporary = marker.with_suffix(".tmp")
        temporary.write_text(stamp, encoding="utf-8")
        temporary.replace(marker)
    print("")
    print("done" if not args.dry_run else "dry run finished: nothing was written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
