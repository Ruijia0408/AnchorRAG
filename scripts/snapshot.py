"""Online SQLite backup and non-destructive recovery to a fresh directory."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time

PREFERENCES = ('Background/settings.json', 'Background/update-mode.json', 'Background/style_pref.json',
               'Background/theme.txt', 'Background/vision-model.txt', 'Background/backup-mode.json')

DATABASES = ('knowledge.sqlite', 'Memory/records.sqlite', 'Experience/records.sqlite')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def transfer(source, target, restore=False):
    source = source.resolve(strict=True)
    target = target.absolute()
    if target.exists() or target.is_symlink() or target.is_junction():
        raise FileExistsError('备份或恢复目标必须为新目录')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.snapshot-') as tmp:
        stage = Path(tmp) / 'data'
        result = _transfer(source, stage, restore)
        stage.rename(target)
        return result


def _transfer(source, target, restore):
    manifest = source / 'snapshot.json'
    if restore and manifest.resolve() != manifest:
        raise ValueError('备份清单不能是链接')
    expected = json.loads(manifest.read_bytes()) if restore else {}
    if restore and (not isinstance(expected, dict) or DATABASES[0] not in expected
                    or set(expected) - set(DATABASES + PREFERENCES)):
        raise ValueError('备份清单无效')
    if not restore and not (source / DATABASES[0]).is_file():
        raise FileNotFoundError('未找到主数据库')
    target.mkdir(parents=True, exist_ok=False)
    result = {}
    for name in DATABASES + PREFERENCES:
        src, dst = source / name, target / name
        if src.resolve() != src:
            raise ValueError(f'不支持链接文件 {name}')
        if restore:
            if name not in expected:
                continue
            # A valid main file hash does not authenticate unlisted WAL transactions.
            if name in DATABASES and any(Path(str(src) + ext).exists()
                                         for ext in ('-wal', '-journal')):
                raise ValueError(f'备份含未校验的数据库日志 {name}')
            if not src.is_file() or digest(src) != expected[name]:
                raise ValueError(f'备份校验失败 {name}')
        elif not src.is_file():
            if name == DATABASES[0] or src.exists():
                raise ValueError(f'无法读取备份文件 {name}')
            continue
        dst.parent.mkdir(exist_ok=True)
        if name in PREFERENCES:
            body = src.read_bytes()
            if restore and hashlib.sha256(body).hexdigest() != expected[name]:
                raise ValueError(f'备份校验失败 {name}')
            if name.endswith('.json'):
                json.loads(body)
            dst.write_bytes(body)
            result[name] = digest(dst)
            continue
        if src.stat().st_size == 0:
            raise ValueError(f'数据库为空 {name}')
        uri = src.as_uri() + ('?mode=ro&immutable=1' if restore else '?mode=ro')
        last_progress = time.monotonic()

        def progress(status, remaining, total):
            nonlocal last_progress
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                if time.monotonic() - last_progress > 30:
                    raise TimeoutError(f'数据库持续占用，备份未完成 {name}')
            else:
                last_progress = time.monotonic()

        with closing(sqlite3.connect(uri, uri=True)) as reader, closing(sqlite3.connect(dst)) as writer:
            reader.backup(writer, pages=256, progress=progress)
            if writer.execute('pragma integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'数据库损坏 {name}')
        if restore and digest(src) != expected[name]:
            raise ValueError(f'恢复期间备份发生变化 {name}')
        result[name] = digest(dst)
    if not restore:
        (target / 'snapshot.json').write_text(json.dumps(result, indent=2), 'utf8')
    return list(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--restore', action='store_true')
    args = parser.parse_args()
    print(transfer(args.source, args.target, args.restore))
