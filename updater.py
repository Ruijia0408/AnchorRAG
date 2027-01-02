"""Install stable AnchorRAG source releases; never extract the entire repository."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

from dbcore import APP_VERSION, atomic_write, write_json
from release_files import CURRENT, REQUIRED, managed

REPO = 'Ruijia0408/AnchorRAG'
RELEASES = f'https://github.com/{REPO}/releases'
LIMIT = 24 * 1024 * 1024


def version(value):
    if not re.fullmatch(r'[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}', value):
        raise ValueError('仅支持稳定版 x.y.z')
    return tuple(map(int, value.split('.')))


def latest_release():
    try:
        req = urllib.request.Request(RELEASES + '/latest', method='HEAD')
        with urllib.request.urlopen(req, timeout=8) as resp:
            latest = resp.geturl().removeprefix(RELEASES + '/tag/v')
        version(latest)
    except (OSError, ValueError):
        with urllib.request.urlopen(f'https://api.github.com/repos/{REPO}/releases/latest', timeout=8) as resp:
            data = json.load(resp)
        if data['draft'] or data['prerelease']:
            raise ValueError('无稳定版本')
        latest = data['tag_name'].removeprefix('v')
        version(latest)
    return latest


def archive(tag):
    version(tag)
    url = f'https://codeload.github.com/{REPO}/zip/refs/tags/v{tag}'
    with urllib.request.urlopen(url, timeout=30) as resp:
        if resp.geturl() != url:
            raise ValueError('下载地址异常')
        payload = resp.read(LIMIT + 1)
    if len(payload) > LIMIT:
        raise ValueError('更新包过大')
    files, seen = {}, set()
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        prefix = f'AnchorRAG-{tag}/'
        if sum(i.file_size for i in z.infolist()) > LIMIT:
            raise ValueError('解压大小超限')
        for item in z.infolist():
            if not item.filename.startswith(prefix):
                raise ValueError('更新包目录错误')
            name = item.filename[len(prefix):]
            if not managed(name):
                continue
            if name.casefold() in seen:
                raise ValueError('更新包文件重名')
            seen.add(name.casefold())
            body = z.read(item)
            if name.endswith('.py'):
                compile(body, name, 'exec')
            files[name] = body
    # Receipt reconstruction may request an older tag that predates the runtime split.
    required = CURRENT if version(tag) > version(APP_VERSION) else REQUIRED
    if not required <= files.keys() or files['VERSION'].strip() != tag.encode():
        raise ValueError('更新包不完整或版本不符')
    return files


def target(root, name):
    path = root / name
    if not managed(name) or path.resolve() != path:
        raise ValueError('更新路径异常')
    return path


def installed_files(root, current):
    """Use the previous install receipt, falling back to the original tag for a fresh ZIP install."""
    receipt = root / 'Background/updates/installed.json'
    if receipt.exists():
        data = json.loads(receipt.read_bytes())
        if data['version'] == current:
            files = {}
            for name, digest in data['hashes'].items():
                path = target(root, name)
                if path.exists():
                    body = path.read_bytes()
                    if hashlib.sha256(body).hexdigest() != digest:
                        raise ValueError(f'{name} 有本地修改，已停止自动覆盖')
                    files[name] = body
            return files
    return archive(current)


def _checksum(body):
    return None if body is None else hashlib.sha256(body).hexdigest()


def _read(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def recover(root):
    journal = root / 'Background/update-pending.json'
    if not journal.exists():
        return
    record = json.loads(journal.read_bytes())
    folder = root / 'Background/updates' / record['backup']
    if not re.fullmatch(r'backup-[a-z0-9_]+', record['backup']):
        raise ValueError('无效的更新备份')
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError('更新备份目录异常')
    if json.loads((folder / 'manifest.json').read_bytes()) != record:
        raise ValueError('更新备份清单不匹配')
    # Validate the entire rollback before changing any file. Support pre-checksum journals.
    plan = []
    for name, existed in reversed(record['files'].items()):
        path = target(root, name)
        saved = target(folder, name).read_bytes() if existed else None
        current = _read(path)
        if 'before' in record:
            if _checksum(saved) != record['before'][name]:
                raise ValueError(f'更新备份校验失败：{name}')
            if _checksum(current) not in (record['before'][name], record['after'][name]):
                raise ValueError(f'更新中断后文件已被修改，保留现场：{name}')
        if current != saved:
            plan.append((path, current, saved))
    receipt = root / 'Background/updates/installed.json'
    original_receipt = _read(folder / 'installed.json')
    if 'receipt' in record and _checksum(original_receipt) != record['receipt']:
        raise ValueError('更新前安装记录校验失败')
    current_receipt = _read(receipt)
    if 'next_receipt' in record and _checksum(current_receipt) not in (record['receipt'], record['next_receipt']):
        raise ValueError('更新中断后安装记录已变化，保留现场')
    for path, current, saved in plan:
        if _read(path) != current:
            raise ValueError(f'回滚期间文件已变化：{path.name}')
        if saved is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write(path, saved)
    if _read(receipt) != current_receipt:
        raise ValueError('回滚期间安装记录已变化，保留现场')
    if original_receipt is None:
        receipt.unlink(missing_ok=True)
    else:
        atomic_write(receipt, original_receipt)
    journal.unlink()


def probe(root):
    # A separate interpreter must load the installed modules, not the console's cached ones.
    command = "import sys; sys.path.insert(0,'packages'); import control,rag,structure,rounds"
    result = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', command], cwd=root,
                            capture_output=True, timeout=45,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise RuntimeError('新版启动检查失败，请检查依赖：' +
                           result.stderr.decode('utf8', 'replace').strip()[-160:])


def apply(root, current, latest, old, new):
    """Caller holds the index lock. Keep old code until a fresh process passes the probe."""
    if (root / '.git').exists():
        raise ValueError('Git 开发目录请使用 Git 更新')
    if version(latest) <= version(current) or (root / 'VERSION').read_text().strip() != current:
        raise ValueError('当前版本已变化，请重启管理中心')
    if new['VERSION'].strip() != latest.encode() or old['VERSION'].strip() != current.encode():
        raise ValueError('更新源版本不匹配')
    journal = root / 'Background/update-pending.json'
    if journal.exists():
        raise RuntimeError('存在未完成更新，请重新启动管理中心')
    changed = {}
    for name in sorted(old.keys() | new.keys(), key=lambda n: (n == 'VERSION', n)):
        path = target(root, name)
        original = path.read_bytes() if path.exists() else None
        if original == new.get(name):
            continue
        if original is not None and (name not in old or
                original.replace(b'\r\n', b'\n') != old[name].replace(b'\r\n', b'\n')):
            raise ValueError(f'{name} 有本地修改，已停止自动覆盖')
        changed[name] = original
    backups = root / 'Background/updates'
    if backups.resolve() != backups:
        raise ValueError('更新备份目录不能是链接')
    backups.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='backup-', dir=backups))
    for name, body in changed.items():
        if body is not None:
            atomic_write(folder / name, body)
    record = dict(backup=folder.name, files={n: b is not None for n, b in changed.items()})
    receipt = backups / 'installed.json'
    previous = _read(receipt)
    if previous is not None:
        atomic_write(folder / 'installed.json', previous)
    next_receipt = json.dumps(dict(version=latest, hashes={
        name: _checksum(body) for name, body in new.items()
    }), ensure_ascii=False, indent=2).encode('utf-8')
    record.update(before={n: _checksum(body) for n, body in changed.items()},
                  after={n: _checksum(new.get(n)) for n in changed},
                  receipt=_checksum(previous), next_receipt=_checksum(next_receipt))
    write_json(folder / 'manifest.json', record)
    write_json(journal, record)
    try:
        for name in changed:
            if _read(target(root, name)) != changed[name]:
                raise ValueError(f'更新期间文件已变化：{name}')
            if name in new:
                atomic_write(root / name, new[name])
            else:
                (root / name).unlink(missing_ok=True)
        probe(root)
        for name, body in new.items():
            if _read(target(root, name)) != body:
                raise ValueError(f'更新后文件校验失败：{name}')
        if _read(receipt) != previous:
            raise ValueError('更新期间安装记录已变化，保留现场')
        atomic_write(receipt, next_receipt)
        journal.unlink()
    except Exception:
        recover(root)
        raise
