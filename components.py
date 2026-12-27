"""Versioned components. Only publish complete, verified files."""
from http.client import HTTPException
import hashlib
import re
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from dbcore import ENGINE, MODELS
from model_manifest import FILES

TOOLS = {'llama': ('llama-server.exe',), 'ffmpeg': ('ffmpeg.exe', 'ffprobe.exe')}
LEGACY = {
    'bge.onnx': (569694530, '0826f8c1ab9edf1801db86c61919d4d108e8bfc0b809ec823ad366882ff0b77d'),
    'bge.json': (17082821, '6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790'),
}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def valid(path, spec, verify=False):
    name, size, sha, _ = spec
    if not path.is_file():
        return False
    actual = path.stat().st_size
    return any(actual == n and (not verify or digest(path) == h)
               for n, h in ((size, sha), LEGACY.get(name, (-1, ''))))


def installed(key, verify=False):
    if key == 'asr_gpu':
        from asr_vulkan import EXE
        if not EXE.is_file():
            return False
    if key in TOOLS:
        return all((ENGINE / n).is_file() and (ENGINE / n).stat().st_size > 0 for n in TOOLS[key])
    return all(valid(MODELS / f[0], f, verify) for f in FILES[key])


def fetch(path, spec, mirror, cancel, progress):
    _, total, sha, url = spec
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + '.part')
    urls = [url]
    if mirror and url.startswith('https://huggingface.co/'):
        urls.insert(0, url.replace('https://huggingface.co/', 'https://hf-mirror.com/'))
    for attempt in range(3):
        if cancel.is_set():
            raise InterruptedError
        offset = part.stat().st_size if part.exists() else 0
        if offset >= total:
            if offset == total and digest(part) == sha:
                part.replace(path)
                return
            part.unlink()
            offset = 0
        if shutil.disk_usage(path.parent).free < total - offset + 32 * 2**20:
            raise ValueError(f'E_SPACE 可用空间不足：{path.parent}')
        try:
            req = urllib.request.Request(urls[attempt % len(urls)], headers={'Range': f'bytes={offset}-'} if offset else {})
            with urllib.request.urlopen(req, timeout=25) as res:
                if res.status == 206:
                    if res.headers.get('Content-Range') != f'bytes {offset}-{total-1}/{total}':
                        raise ValueError('E_RANGE 分段范围不匹配')
                elif res.status == 200:
                    offset = 0
                else:
                    raise ValueError('E_HTTP 下载响应异常')
                if int(res.headers.get('Content-Length', total-offset)) != total-offset:
                    raise ValueError('E_SIZE 文件长度不匹配')
                with part.open('ab' if offset else 'wb') as out:
                    while block := res.read(512 * 1024):
                        if cancel.is_set():
                            raise InterruptedError
                        offset += len(block)
                        if offset > total:
                            raise ValueError('E_SIZE 超过预期长度')
                        out.write(block)
                        progress(offset, len(block))
            if offset != total:
                raise ValueError('E_NET 下载中断')
            if digest(part) != sha:
                part.unlink()
                raise ValueError('E_HASH 校验失败')
            part.replace(path)
            return
        except InterruptedError:
            raise
        except (OSError, ValueError, HTTPException) as exc:
            if attempt == 2:
                raise RuntimeError(f'{path.name}: {exc}') from exc
            if cancel.wait(1):
                raise InterruptedError


def install_tool(key, archive):
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory(dir=ENGINE) as tmp:
        stage = Path(tmp)
        for item in z.infolist():
            name = Path(item.filename).name
            if name in TOOLS[key] or re.fullmatch(r'[\w.+-]+\.dll', name, re.I) or name.lower().startswith('license'):
                if name.lower().startswith('license'):
                    name = key + '-' + name
                with z.open(item) as src, (stage / name).open('wb') as dst:
                    shutil.copyfileobj(src, dst)
        if not all((stage / n).is_file() for n in TOOLS[key]):
            raise ValueError('E_ENGINE 引擎包不完整')
        for p in sorted(stage.iterdir(), key=lambda p: p.suffix == '.exe'):
            p.replace(ENGINE / p.name)
    archive.unlink()


def prepare(key, mirror, cancel, report):
    if key in TOOLS and installed(key):
        return
    for spec in FILES[key]:
        if cancel.is_set():
            raise InterruptedError
        dest = (ENGINE if key in TOOLS else MODELS) / spec[0]
        report(spec, 0, 0)
        if not valid(dest, spec, True):
            fetch(dest, spec, mirror, cancel, lambda count, delta: report(spec, count, delta))
        if key in TOOLS:
            install_tool(key, dest)
        report(spec, spec[1], 0)
    if key == 'asr_gpu':
        import asr_vulkan
        asr_vulkan.install()
