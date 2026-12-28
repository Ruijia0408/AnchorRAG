"""Online SQLite backup and non-destructive recovery to a fresh directory."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import shutil
import time

PREFERENCES = ('Background/settings.json', 'Background/update-mode.json', 'Background/style_pref.json',
               'Background/theme.txt', 'Background/vision-model.txt', 'Background/backup-mode.json')

DATABASES = ('knowledge.sqlite', 'Memory/records.sqlite', 'Experience/records.sqlite')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _materials(root):
    """Never follow links or silently skip an inaccessible directory."""
    folder=root/'Documents'
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
        raise ValueError('需要独立的 Documents 目录')
    result={}
    def walk(path):
        for p in path.iterdir():
            if p.is_symlink() or p.is_junction() or p.resolve(strict=True)!=p:
                raise ValueError('原件目录包含链接，已停止')
            name=p.relative_to(folder).as_posix()
            if p.is_dir():
                result[name]=None
                walk(p)
            elif p.is_file():
                result[name]=digest(p)
            else:
                raise ValueError('存在不支持的文件类型')
    walk(folder)
    return result


def _copy_materials(source, stage, inventory):
    folder=stage/'Documents'
    folder.mkdir()
    for name,expected in inventory.items():
        # Use only names obtained from the directory walk, never paths supplied by a manifest.
        p=source/'Documents'/name
        if p.resolve(strict=True)!=p or p.is_junction() or p.is_symlink():
            raise ValueError('备份期间原件路径变化')
        dst=folder/name
        if expected is None:
            dst.mkdir()
        else:
            shutil.copy2(p,dst,follow_symlinks=False)
    if _materials(stage)!=inventory or _materials(source)!=inventory:
        raise ValueError('文件变化或校验失败，请在空闲时重试')


def transfer(source, target, restore=False, *, materials=False):
    source = source.resolve(strict=True)
    target = target.absolute()
    if target.exists() or target.is_symlink() or target.is_junction():
        raise FileExistsError('备份或恢复目标必须为新目录')
    manifest=source/'materials.json'
    if restore and (manifest.exists() or manifest.is_symlink()) and not materials:
        raise ValueError('完整快照请显式使用 --materials 恢复')
    if materials:
        if target.resolve().is_relative_to(source):
            raise ValueError('完整快照目标必须位于源目录之外')
        inventory=_materials(source)
        if restore:
            if manifest.resolve()!=manifest or not manifest.is_file():
                raise ValueError('缺少原件清单')
            info=json.loads(manifest.read_bytes())
            if (info.get('documents')!=inventory or (source/'snapshot.json').resolve()!=source/'snapshot.json'
                    or info.get('snapshot')!=digest(source/'snapshot.json')):
                raise ValueError('原件清单与快照不一致')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.snapshot-') as tmp:
        stage = Path(tmp) / 'data'
        result = _transfer(source, stage, restore)
        if materials:
            _copy_materials(source,stage,inventory)
            if not restore:
                info={'snapshot':digest(stage/'snapshot.json'),'documents':inventory}
                (stage/'materials.json').write_text(json.dumps(info,ensure_ascii=False),'utf8')
            result.append('Documents')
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


def retention(folder, days):
    """List old snapshots for manual review. Never delete or follow links."""
    if days < 1:
        raise ValueError('保留天数必须为正整数')
    groups={True:[],False:[]}
    for item in folder.iterdir():
        manifest=item/'snapshot.json'
        if (item.is_symlink() or item.is_junction() or not item.is_dir()
                or manifest.is_symlink() or not manifest.is_file()):
            continue
        groups[(item/'materials.json').is_file()].append((manifest.stat().st_mtime,item.name))
    result=[]
    for full,items in groups.items():
        for index,(stamp,name) in enumerate(sorted(items,reverse=True)):
            old=time.time()-stamp>=days*86400
            result.append(dict(folder=name,materials=full,review=bool(index and old)))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path,nargs='?')
    parser.add_argument('--retention-days',type=int,help='List age-based review candidates only')
    parser.add_argument('--restore', action='store_true')
    parser.add_argument('--materials', action='store_true',help='Include original Documents in a separate, private snapshot')
    args = parser.parse_args()
    if args.retention_days is not None:
        if args.target or args.restore or args.materials:
            parser.error('Retention review takes only a snapshot parent directory')
        print(json.dumps(retention(args.source,args.retention_days),ensure_ascii=False,indent=2))
    elif not args.target:
        parser.error('Provide a new destination directory')
    else:
        print(transfer(args.source, args.target, args.restore, materials=args.materials))
