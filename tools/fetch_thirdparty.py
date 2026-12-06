"""Downloads every third-party source the build needs. The installer runs it by itself; you never have to.

Each part goes to a fixed place, is pinned to an exact upstream version and is fetched only once (a marker file
records that it finished):

  sdk     the large libraries of the ReXGlue SDK (FFmpeg, SDL3, glslang, ...) into sdk/thirdparty. That folder already
          carries the files this fork changed; they are kept. Upstream: rexglue-sdk v0.10.0 and its submodules.
  app     plume, uam, imgui and reblue-XenosRecomp into deps/app-thirdparty: the versions published with
          renut-nx 1.0.0 (ChanseyIsTheBest/renut-nx), plus the nine files this port changes
          (install/thirdparty_overlay) and Microsoft's DirectX Shader Compiler v1.9.2607 for XenosRecomp.
  spirv   SPIRV-Cross (Khronos, tag vulkan-sdk-1.3.296.0) into deps/SPIRV-Cross, for the PC shader tools.

Usage:
    py -3 tools/fetch_thirdparty.py               fetch whatever is still missing (needs git and the network)
    py -3 tools/fetch_thirdparty.py sdk app       only these parts
    py -3 tools/fetch_thirdparty.py --source DIR  fill the SDK part from a local rexglue-sdk checkout instead
    py -3 tools/fetch_thirdparty.py --force       fetch again even if a part is marked as done
"""
import argparse
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
import urllib.request
from urllib.parse import urljoin
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPS = os.path.join(ROOT, 'deps')
MARKER = '.fetched'

SDK_UPSTREAM = 'https://github.com/rexglue/rexglue-sdk.git'
SDK_COMMIT = 'c94f5ebdcb3c9d1a460ca48e04f9758448f8d518'  # v0.10.0

APP_UPSTREAM = 'https://github.com/ChanseyIsTheBest/renut-nx.git'
APP_COMMIT = 'e1f1d01f272145bdafbf0ec22dd102d7cd6fe848'  # renut-nx 1.0.0: the public build
APP_FOLDERS = ('plume', 'uam', 'imgui', 'reblue-XenosRecomp')
# Present in that commit but not part of the tree this port was built and tested with.
APP_EXTRAS = ('plume/plume_deko3d_region.h', 'plume/contrib/D3D12MemoryAllocator/bin/D3D12Sample.exe')

DXC_URL = ('https://github.com/microsoft/DirectXShaderCompiler/releases/download/v1.9.2607/'
           'dxc_2026_07_29.zip')
DXC_FILES = {  # file inside the release ZIP -> SHA-256 of the copy the port was built with
    'bin/x64/dxc.exe': '980a3a4c6e5c88f5737dde321e548860021d58fa2349790d4e572805cb298293',  # sha256
    'bin/x64/dxcompiler.dll': None,
    'bin/x64/dxil.dll': None,
    'bin/x64/dxv.exe': None,
    'lib/x64/dxcompiler.lib': None,
    'lib/x64/dxil.lib': None,
}

SPIRV_UPSTREAM = 'https://github.com/KhronosGroup/SPIRV-Cross.git'
SPIRV_TAG = 'vulkan-sdk-1.3.296.0'


def run(*args, cwd=None):
    print('   >', ' '.join(args), flush=True)
    subprocess.run(args, cwd=cwd, check=True)


def preserve(path):
    if os.path.lexists(path):
        backup = os.path.join(ROOT, 'work', 'respaldo_base')
        os.makedirs(backup, exist_ok=True)
        shutil.move(path, os.path.join(backup, os.path.basename(path) + '-' + uuid.uuid4().hex))


def done(folder):
    return os.path.isfile(os.path.join(folder, MARKER))


def mark(folder, text):
    with open(os.path.join(folder, MARKER), 'w', encoding='utf-8') as fh:
        fh.write(text + '\n')


def need_git():
    if not shutil.which('git'):
        sys.exit('git is needed to download the dependencies: install Git for Windows (https://git-scm.com/) '
                 'or run: winget install Git.Git')


def copy_missing(source, target):
    """Copies every file under source that target does not have. Returns (copied, kept)."""
    copied = kept = 0
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = [d for d in dirnames if d != '.git']
        # Symbolic links to directories are listed with the directories; os.walk does not follow them.
        entries = list(filenames) + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]
        for name in entries:
            if name == '.git':
                continue
            src = os.path.join(dirpath, name)
            dst = os.path.join(target, os.path.relpath(src, source))
            if os.path.lexists(dst):
                kept += 1
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.islink(src):
                try:
                    os.symlink(os.readlink(src), dst)
                except (OSError, NotImplementedError):
                    continue  # no symlink support (Windows without privileges): only used by unused vendored demos
            else:
                shutil.copy2(src, dst)
            copied += 1
    return copied, kept


def resolve_symlink_stubs(target):
    """Git for Windows without symlink support checks a symbolic link out as a small text file holding the link's
    target path (libmspack's cabextract/mspack/*.c, for example), which then fails to compile. Replaces each such
    stub that points to an existing file with that file's content. Returns the number of files replaced."""
    fixed = 0
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d != '.git']
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or not 0 < os.path.getsize(path) <= 300:
                continue
            with open(path, 'rb') as f:
                data = f.read().strip()
            if b'\n' in data or b' ' in data or b'/' not in data:
                continue
            linked = os.path.normpath(os.path.join(dirpath, data.decode('ascii', 'replace')))
            if os.path.isfile(linked) and os.path.realpath(linked) != os.path.realpath(path):
                shutil.copyfile(linked, path)
                fixed += 1
    return fixed


def git_fetch_commit(work, url, commit, sparse=None):
    """A shallow checkout of one commit (optionally only some folders), without symlinks or line-ending changes."""
    if os.path.isdir(os.path.join(work, '.git')):
        head = subprocess.run(['git', 'rev-parse', '--verify', 'HEAD'], cwd=work,
                              capture_output=True, text=True)
        if head.returncode == 0 and head.stdout.strip() == commit:
            return
    run('git', 'init', '-q', work)
    for key, value in (('core.autocrlf', 'false'), ('core.symlinks', 'false'), ('core.longpaths', 'true')):
        run('git', 'config', key, value, cwd=work)
    run('git', 'config', 'remote.origin.url', url, cwd=work)
    if sparse:
        run('git', 'sparse-checkout', 'set', '--no-cone', *sparse, cwd=work)
    filters = ['--filter=blob:none'] if sparse else []
    run('git', 'fetch', '-q', '--depth', '1', *filters, 'origin', commit, cwd=work)
    run('git', 'checkout', '-q', 'FETCH_HEAD', cwd=work)


def fetch_submodules(work, url):
    """Check out the gitlinks from each pinned tree using native Git commands."""
    manifest = os.path.join(work, '.gitmodules')
    if not os.path.isfile(manifest):
        return
    links = {}
    for record in subprocess.check_output(['git', 'ls-tree', '-rz', 'HEAD'], cwd=work).split(b'\0'):
        if not record:
            continue
        info, path = record.split(b'\t', 1)
        mode, _, commit = info.split()
        if mode == b'160000':
            links[path.decode('utf-8')] = commit.decode('ascii')
    if not links:
        return
    entries = subprocess.run(
        ['git', 'config', '-f', manifest, '--get-regexp', r'^submodule[.].*[.]path$'],
        cwd=work, capture_output=True, text=True)
    if entries.returncode == 1 and not entries.stderr:
        return  # the upstream file is empty or contains only comments
    entries.check_returncode()
    for entry in entries.stdout.splitlines():
        key, path = entry.split(' ', 1)
        if path not in links:
            continue
        module_url = subprocess.check_output(
            ['git', 'config', '-f', manifest, '--get', key[:-4] + 'url'],
            cwd=work, text=True).strip()
        if module_url.startswith(('./', '../')):
            module_url = urljoin(url + '/', module_url)
        folder = os.path.join(work, path)
        git_fetch_commit(folder, module_url, links[path])
        fetch_submodules(folder, module_url)


# --- the parts ---------------------------------------------------------------------------------------------------
def fetch_sdk(source=None, force=False):
    target = os.path.join(ROOT, 'sdk', 'thirdparty')
    required = ('FFmpeg/libavcodec/avcodec.h', 'sdl3/CMakeLists.txt', 'glslang/CMakeLists.txt',
                'fmt/CMakeLists.txt', 'tomlplusplus/CMakeLists.txt', 'spirv-tools/CMakeLists.txt')
    if done(target) and not force and all(os.path.isfile(os.path.join(target, p)) for p in required):
        print('sdk: already downloaded')
        return
    print('sdk: the ReXGlue SDK libraries (FFmpeg, SDL3, glslang, ...), a few hundred MB')
    os.makedirs(target, exist_ok=True)
    if source:
        src = os.path.join(os.path.abspath(source), 'thirdparty')
        if not os.path.isdir(src):
            sys.exit(f'{src} not found: --source must be a rexglue-sdk checkout')
        copied, kept = copy_missing(src, target)
    else:
        need_git()
        os.makedirs(DEPS, exist_ok=True)
        work = os.path.join(DEPS, 'sdk-source-' + SDK_COMMIT[:8])
        git_fetch_commit(work, SDK_UPSTREAM, SDK_COMMIT)
        fetch_submodules(work, SDK_UPSTREAM)
        copied, kept = copy_missing(os.path.join(work, 'thirdparty'), target)
        preserve(work)
    missing = [path for path in required if not os.path.isfile(os.path.join(target, path))]
    if missing:
        raise RuntimeError('SDK download is incomplete: ' + ', '.join(missing))
    stubs = resolve_symlink_stubs(target)
    print(f'   {copied} files copied, {kept} files of this fork kept, {stubs} symlink stubs resolved')
    mark(target, SDK_COMMIT)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def fetch_app(force=False):
    target = os.path.join(DEPS, 'app-thirdparty')
    if done(target) and not force:
        print('app: already downloaded')
        return
    need_git()
    print('app: plume, uam, imgui and XenosRecomp (renut-nx 1.0.0) and the DirectX Shader Compiler')
    preserve(target)
    os.makedirs(DEPS, exist_ok=True)
    work = tempfile.mkdtemp(prefix='renut-', dir=DEPS)
    try:
        git_fetch_commit(work, APP_UPSTREAM, APP_COMMIT, sparse=['/app/thirdparty/' + f + '/' for f in APP_FOLDERS])
        os.makedirs(target)
        for folder in APP_FOLDERS:
            shutil.copytree(os.path.join(work, 'app', 'thirdparty', folder), os.path.join(target, folder),
                            ignore=shutil.ignore_patterns('.git'))
    finally:
        preserve(work)
    for extra in APP_EXTRAS:
        path = os.path.join(target, *extra.split('/'))
        if os.path.isfile(path):
            preserve(path)
    overlay = os.path.join(ROOT, 'install', 'thirdparty_overlay')
    changed = 0
    for dirpath, _, filenames in os.walk(overlay):
        for name in filenames:
            src = os.path.join(dirpath, name)
            dst = os.path.join(target, os.path.relpath(src, overlay))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            changed += 1
    print(f'   {changed} files of this port applied over them')

    print('   downloading ' + DXC_URL)
    with urllib.request.urlopen(DXC_URL, timeout=120) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    names = {n.replace('\\', '/').lstrip('./'): n for n in archive.namelist()}
    dxc = os.path.join(target, 'reblue-XenosRecomp', 'thirdparty', 'dxc-bin')
    for inner, expected in DXC_FILES.items():
        if inner not in names:
            sys.exit('the DirectX Shader Compiler download has no ' + inner)
        data = archive.read(names[inner])
        if expected and sha256_bytes(data) != expected:
            sys.exit('the DirectX Shader Compiler download is not the expected version (%s)' % inner)
        dst = os.path.join(dxc, *inner.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, 'wb') as fh:
            fh.write(data)
    print('   DirectX Shader Compiler v1.9.2607 in place')
    mark(target, APP_COMMIT)


def fetch_spirv(force=False):
    target = os.path.join(DEPS, 'SPIRV-Cross')
    if done(target) and not force:
        print('spirv: already downloaded')
        return
    need_git()
    print('spirv: SPIRV-Cross ' + SPIRV_TAG)
    preserve(target)
    os.makedirs(DEPS, exist_ok=True)
    git_fetch_commit(target, SPIRV_UPSTREAM, 'refs/tags/' + SPIRV_TAG)
    preserve(os.path.join(target, '.git'))
    mark(target, SPIRV_TAG)


def fetch(parts=('sdk', 'app', 'spirv'), source=None, force=False):
    if 'sdk' in parts:
        fetch_sdk(source, force)
    if 'app' in parts:
        fetch_app(force)
    if 'spirv' in parts:
        fetch_spirv(force)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('parts', nargs='*', help='which parts: sdk, app, spirv (default: all)')
    parser.add_argument('--source', help='local rexglue-sdk checkout (submodules initialised) for the sdk part')
    parser.add_argument('--force', action='store_true', help='download again even if already done')
    args = parser.parse_args()
    unknown = set(args.parts) - {'sdk', 'app', 'spirv'}
    if unknown:
        parser.error('unknown parts: ' + ', '.join(sorted(unknown)))
    fetch(args.parts or ('sdk', 'app', 'spirv'), args.source, args.force)
    print('dependencies ready')


if __name__ == '__main__':
    main()
