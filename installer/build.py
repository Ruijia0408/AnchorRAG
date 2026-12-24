"""Build Windows x64 artifacts with a full CPython 3.13 build host."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / 'dist'
VERSION = (ROOT / 'VERSION').read_text().strip()
NAME = f'AnchorRAG-{VERSION}-win-x64'
PY_SHA = '76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0'


def digest(p):
    with p.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def runtime(dest, cache):
    archive = cache / 'python.zip'
    if not archive.exists():
        urllib.request.urlretrieve('https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip', archive)
    if digest(archive) != PY_SHA:
        raise ValueError('Invalid Python archive: ' + str(archive))
    with zipfile.ZipFile(archive) as z:
        z.extractall(dest)
    host = Path(sys.base_prefix)
    for name in ('tcl', 'Lib/tkinter'):
        shutil.copytree(host / name, dest / name, ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('_tkinter.pyd', 'tcl86t.dll', 'tk86t.dll', 'zlib1.dll'):
        shutil.copy2(host / 'DLLs' / name, dest)
    site = dest / 'Lib/site-packages'
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-compile', '--no-warn-script-location',
                    '--only-binary=:all:', '--require-hashes', '--target', site,
                    '-r', ROOT / 'installer/windows.lock'], check=True)
    if (site / 'Scripts').is_dir():
        shutil.rmtree(site / 'Scripts')
    (dest / 'python313._pth').write_text(
        'python313.zip\n.\n..\nLib\nLib/site-packages\nLib/site-packages/win32\n'
        'Lib/site-packages/win32/lib\nLib/site-packages/Pythonwin\nimport site\n')
    (dest / 'sitecustomize.py').write_text('import pywin32_bootstrap\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--iscc', default='ISCC.exe')
    parser.add_argument('--offline-models', type=Path, help='Also export a verified offline retrieval ZIP')
    args = parser.parse_args()
    assert sys.version_info[:2] == (3, 13) and sys.maxsize > 2**32
    cache = ROOT / 'Background/build11'
    cache.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST) as work:
        app = Path(work) / 'app'
        runtime(app / 'runtime', cache)
        for rel in subprocess.check_output(['git', 'ls-files'], cwd=ROOT).decode().splitlines():
            path = Path(rel)
            if path.parts[0] in ('console', 'scripts', 'agent-presets') or (
                len(path.parts) == 1 and (path.suffix in ('.py', '.md', '.bat', '.ps1', '.txt') or rel in ('LICENSE', 'VERSION'))
            ):
                (app / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / path, app / path)
        with tempfile.TemporaryDirectory() as data:
            subprocess.run([app / 'runtime/python.exe', '-B', '-X', 'utf8', '-c',
                            'import control, rag, win32crypt, tkinter, cv2, pymupdf, sherpa_onnx, mcp.server.mcpserver; tkinter.Tk().destroy()'],
                           cwd=app, env=dict(os.environ, ANCHORRAG_DATA=data), check=True)
        portable = Path(shutil.make_archive(str(DIST / (NAME + '-portable')), 'zip', app))
        subprocess.run([args.iscc, f'/DSource={app}', f'/DVersion={VERSION}', f'/O{DIST}',
                        ROOT / 'installer/AnchorRAG.iss'], check=True)
        setup = DIST / (NAME + '-setup.exe')
        products = [portable, setup]
        if args.offline_models:
            sys.path.insert(0, str(ROOT))
            from model_manifest import FILES
            inputs = [f for k in ('bge', 'rank') for f in FILES[k]]
            for name, size, sha, _ in inputs:
                path = args.offline_models / name
                if path.stat().st_size != size or digest(path) != sha:
                    raise ValueError(f'Invalid offline component: {name}')
            products.append(DIST / (NAME + '-retrieval.zip'))
            with zipfile.ZipFile(products[-1], 'w') as z:
                for name, *_ in inputs:
                    z.write(args.offline_models / name, name)
        (DIST / 'SHA256SUMS.txt').write_text(''.join(f'{digest(p)}  {p.name}\n' for p in products))


if __name__ == '__main__':
    main()
