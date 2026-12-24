"""Online SQLite backup and non-destructive recovery to a fresh directory."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

PREFERENCES = ('Background/settings.json', 'Background/update-mode.json', 'Background/style_pref.json',
               'Background/theme.txt', 'Background/vision-model.txt', 'Background/backup-mode.json')

DATABASES = ('knowledge.sqlite', 'Memory/records.sqlite', 'Experience/records.sqlite')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def transfer(source, target, restore=False):
    source, target = source.resolve(), target.resolve()
    manifest = source / 'snapshot.json'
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
            if digest(src) != expected[name]:
                raise ValueError(f'备份校验失败 {name}')
        elif not src.is_file():
            continue
        dst.parent.mkdir(exist_ok=True)
        if name in PREFERENCES:
            body = src.read_bytes()
            if name.endswith('.json'):
                json.loads(body)
            dst.write_bytes(body)
            result[name] = digest(dst)
            continue
        with closing(sqlite3.connect(src.as_uri() + '?mode=ro', uri=True)) as reader, closing(sqlite3.connect(dst)) as writer:
            reader.backup(writer, pages=256)
            if writer.execute('pragma integrity_check').fetchall() != [('ok',)]:
                raise ValueError(f'数据库损坏 {name}')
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
