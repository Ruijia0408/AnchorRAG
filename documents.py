"""Filesystem operations for the console. Use the Windows Recycle Bin for deletes."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import os
import secrets
import shutil
import tempfile
import time

import catalog
import material_notes
import source
from dbcore import BACKGROUND, DOCS, table_exists

TABLES = ('stamp', 'source_page', 'origin', 'filing', 'media_info', 'media_slot', 'speech_link')


def resolve(name, *, root=False):
    if root and name == '':
        return DOCS
    if not isinstance(name, str) or not name or '\\' in name or Path(name).is_absolute():
        raise ValueError('请选择资料库内的项目')
    parts = name.split('/')
    if (len(parts) > 24 or any(not part or part.startswith(('.', '~$')) for part in parts)
            or parts[0].casefold() == catalog.INBOX.casefold()):
        raise ValueError('不能操作隐藏目录、投递箱或无效路径')
    path = catalog.safe(DOCS.joinpath(*parts))
    if path.exists():
        # Match the actual casing used by SQLite and by full-reading jobs.
        actual = path.resolve().relative_to(DOCS.resolve())
        if actual.as_posix() != name:
            raise ValueError('名称或路径已变化，请刷新')
    return path


def leaf(name):
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or len(name) > 180:
        raise ValueError('请填写单个有效名称')
    resolve(name)
    return name


class MoveConflict(ValueError):
    pass


class IndexBusy(ValueError):
    pass


@contextmanager
def exclusive():
    import msvcrt
    with (BACKGROUND / 'sync.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise IndexBusy('索引正在处理，请等待本轮结束再操作') from exc
        yield


def scan(paths):
    """Include non-indexed files in confirmation and detect changes before deleting."""
    h = hashlib.sha256()
    count = size = 0
    for p in paths:
        def visit(item):
            nonlocal count, size
            if item.is_symlink() or item.is_junction():
                raise ValueError(f'包含链接，无法操作：{item.name}')
            st = item.stat()
            changed = source.change_time(item, st)
            h.update(repr((str(item), st.st_ino, st.st_mtime_ns, st.st_size, changed)).encode())
            if item.is_dir():
                for child in sorted(item.iterdir()):
                    visit(child)
            else:
                count += 1
                size += st.st_size
        visit(p)
    return dict(count=count, size=size, stamp=h.hexdigest())


def selected(names):
    if not isinstance(names, list) or not names:
        raise ValueError('请选择需要操作的资料')
    paths = [resolve(n) for n in names]
    unique = set(paths)
    if len(unique) != len(paths) or any(unique.intersection(p.parents) for p in paths):
        raise ValueError('不能重复选择或同时选择父子目录')
    for p in paths:
        if not p.exists():
            raise ValueError(f'项目已变化，请刷新：{p.name}')
        if p.is_file() and p.suffix.lower() not in source.allowed | catalog.MEDIA:
            raise ValueError('仅支持管理资料文件')
    return paths


def expand(paths):
    for p in paths:
        yield p, p
        if p.is_file() and p.suffix.lower() in catalog.MEDIA:
            sides = catalog.speech.sidecars(p)
            if sides and any(q != p and q.stem.casefold() == p.stem.casefold()
                             and q.suffix.lower() in catalog.MEDIA for q in p.parent.iterdir()):
                raise ValueError('同名媒体共用字幕，请先分开存放')
            for side in sides:
                yield side, p


def update_index(c, pairs, deleting):
    """Use exact paths so equal-content files retain their own labels and media links."""
    tables = [t for t in TABLES if table_exists(c, t)]
    courses = set()
    for src, dst in pairs:
        courses.add(catalog.course(src) or src.name)
        if not deleting:
            courses.add(catalog.course(dst) or dst.name)
        for table in tables:
            prefix = str(src) + os.sep
            where = 'path=? or substr(path,1,?)=?'
            args = (str(src), len(prefix), prefix)
            if deleting:
                c.execute(f'delete from {table} where {where}', args)
            else:
                c.execute(f'update {table} set path=? || substr(path,?) where {where}',
                          (str(dst), len(str(src))+1, *args))
    c.executemany('delete from study_section where course=?', [(k,) for k in courses])


def _identity(path):
    st = path.stat()
    return f'{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}'


def _apply_paths(c, pairs):
    material_notes.relocate(c, pairs)
    update_index(c, pairs, False)
    follow_moves(c, pairs)


def recover_moves(c):
    """Under sync.lock, reconcile interrupted moves without touching any originals."""
    if not table_exists(c, 'pending_move'):
        return
    entries = c.execute('select src,dst,identity from pending_move order by rowid').fetchall()
    if not entries:
        return
    moved = []
    for old, new, identity in entries:
        src, dst = resolve(old), resolve(new)
        if src.exists() and _identity(src) == identity:
            continue
        if source.missing(src) and dst.exists() and _identity(dst) == identity:
            moved.append((src, dst))
        else:
            raise MoveConflict(f'中断的移动无法自动核对，请检查原位置和目标：{old} → {new}')
    with c:
        c.execute('begin immediate')
        if moved:
            _apply_paths(c, moved)
        c.execute('delete from pending_move')


def apply_pairs(c, pairs, op):
    targets = set()
    for src, dst in pairs:
        if dst == src or dst.is_relative_to(src):
            raise ValueError('请选择其他位置，不能放入自身或子目录')
        if dst in targets or dst.exists() or dst.is_symlink() or dst.is_junction():
            raise ValueError(f'已有同名项目，未覆盖：{dst.name}')
        targets.add(dst)
    if op in ('move', 'copy', 'rename'):
        for src, dst in pairs:
            if src.is_file() and src.suffix.lower() in catalog.MEDIA:
                if catalog.speech.sidecars(dst):
                    raise ValueError('目标目录已有同名字幕')
                if catalog.speech.sidecars(src) and any(
                    q.stem.casefold() == dst.stem.casefold() and q.suffix.lower() in catalog.MEDIA
                    for q in dst.parent.iterdir()
                ):
                    raise ValueError('目标目录已有同名媒体，字幕可能冲突')
    c.execute('pragma synchronous=FULL')
    recover_moves(c)
    changed = []
    if op != 'copy':
        # Persist intent before the first rename. Completion and index edits commit together.
        identities = {src: _identity(src) for src, _ in pairs}
        with c:
            c.execute('create table if not exists pending_move(src text primary key,dst text,identity text)')
            c.executemany('insert into pending_move values(?,?,?)',
                          [(catalog.rel(a), catalog.rel(b), identities[a]) for a, b in pairs])
    try:
        c.execute('begin immediate')
        for src, dst in pairs:
            if op == 'copy':
                with tempfile.TemporaryDirectory(prefix='.copy-', dir=DOCS.parent) as staging:
                    tmp = Path(staging) / 'payload.part'
                    if src.is_dir():
                        shutil.copytree(src, tmp, symlinks=True)
                        scan([tmp])
                    else:
                        shutil.copy2(src, tmp)
                    tmp.rename(dst)
                    changed.append((src, dst, None))
            else:
                identity = identities[src]
                if _identity(src) != identity:
                    raise ValueError('移动期间来源已变化，请刷新')
                src.rename(dst)
                changed.append((src, dst, identity))
        if op != 'copy':
            _apply_paths(c, pairs)
            c.execute('delete from pending_move')
        else:
            material_notes.relocate(c, pairs, copy=True)
            for _, dst in pairs:
                for item in (dst.rglob('*') if dst.is_dir() else [dst]):
                    if item.is_file() and item.suffix.lower() in catalog.MEDIA:
                        catalog.media_v1.register(c, item)
        c.commit()
    except Exception as exc:
        c.rollback()
        if op == 'copy' and changed:
            # A published folder may already contain files added by another application.
            raise ValueError(f'复制未完成，已写入的 {len(changed)} 项已保留，请核对目标和备注') from exc
        conflicts = []
        for src, dst, identity in reversed(changed):
            try:
                if src.exists() or _identity(dst) != identity:
                    conflicts.append(dst.name)
                else:
                    dst.rename(src)
            except OSError:
                conflicts.append(dst.name)
        if conflicts:
            raise ValueError('回退冲突，保留两处文件，请核对：' + '、'.join(conflicts[:5])) from exc
        if op != 'copy':
            with c:
                c.execute('delete from pending_move')
        raise


def references(c, paths):
    if not table_exists(c, 'unit'):
        return []
    return [name for name, in c.execute('select distinct name from unit')
            if any((DOCS / name).is_relative_to(src) for src in paths)]


def follow_moves(c, pairs):
    """Keep existing task IDs and evidence hashes, changing only relocated paths."""
    for table, column in (('unit', 'name'), ('job', 'scope')):
        if not table_exists(c, table):
            continue
        for src, dst in pairs:
            old, new = str(src.relative_to(DOCS)), str(dst.relative_to(DOCS))
            for a, b, slash in ((old, new, os.sep), (catalog.rel(src), catalog.rel(dst), '/')):
                c.execute(f'update {table} set {column}=? || substr({column},?) '
                          f'where {column}=? or substr({column},1,?)=?',
                          (b, len(a)+1, a, len(a)+1, a+slash))


# One short-lived operation per console, never accept client-supplied undo paths.
_last_move = {}


def undo_move(token):
    if not token or token != _last_move.get('token') or time.monotonic() > _last_move['expires']:
        raise ValueError('撤销已过期，请刷新后手动移动')
    reverse = [(resolve(dst), resolve(src)) for src, dst in _last_move['pairs']]
    if any(not a.exists() or not b.parent.is_dir() for a, b in reverse):
        raise ValueError('原目录或目标已变化，无法撤销')
    if any(p.stat().st_ino != inode for p, inode in _last_move['parents'].items()):
        raise ValueError('原目录已变化，无法撤销')
    if scan([a for a, _ in reverse])['stamp'] != _last_move['stamp']:
        raise ValueError('移动后的资料已变化，无法撤销')
    with catalog.connection() as c:
        apply_pairs(c, reverse, 'move')
    _last_move.clear()
    return {'destination': catalog.rel(reverse[0][1])}


def manage(d, recycle):
    op = d['op']
    if op == 'undoMove':
        return undo_move(d.get('token'))
    if op == 'open':
        p = resolve(d['path'], root=True)
        os.startfile(p if p.is_dir() else p.parent)
        return {'ok': True}
    paths = selected(d['paths'])
    expanded = list(expand(paths))
    items = [p for p, _ in expanded]
    info = scan(items)
    if op in ('preview', 'delete'):
        with catalog.connection() as c:
            if op == 'delete':
                recover_moves(c)
            refs = references(c, paths)
            info['references'] = len(refs)
            info['stamp'] = hashlib.sha256(repr((info['stamp'], sorted(refs))).encode()).hexdigest()
            if op == 'preview':
                return info
            if d.get('stamp') != info['stamp']:
                raise ValueError('内容已变化，请重新确认删除')
            try:
                recycle(items)
            finally:
                removed = [(p, None) for p in items if source.missing(p)]
                if removed:
                    material_notes.relocate(c, removed)
                    update_index(c, removed, True)
                    c.commit()
            if len(removed) != len(items):
                raise ValueError(f'已移除 {len(removed)}/{len(items)} 项，请刷新确认')
        return {'ok': True}
    if op not in ('move', 'copy', 'rename'):
        raise ValueError('无效操作')
    if op == 'rename' and len(paths) != 1:
        raise ValueError('重命名只能选择一项')
    parent = paths[0].parent if op == 'rename' else resolve(d['target'], root=True)
    create = op != 'rename' and d.get('newFolder')
    if create:
        parent = resolve(catalog.rel(parent / leaf(create)))
        if parent.exists() or any(parent.is_relative_to(p) for p in paths):
            raise ValueError('请选择其他位置或使用未占用的文件夹名称')
    if op != 'rename' and parent == DOCS and any(p.is_file() for p in paths):
        raise ValueError('请选择一个知识库或子目录')
    if not create and not parent.is_dir():
        raise ValueError('请选择已有目录')
    pairs = []
    for p, owner in expanded:
        name = leaf(d['name']) if op == 'rename' else owner.name
        if owner.is_file() and not name.lower().endswith(owner.suffix.lower()):
            name += owner.suffix
        dst = parent / name
        if p != owner:
            dst = dst.with_suffix(p.suffix)
        pairs.append((p, resolve(catalog.rel(dst))))

    if create:
        parent.mkdir()
    try:
        with catalog.connection() as c:
            apply_pairs(c, pairs, op)
    except Exception:
        if create:
            try:
                parent.rmdir()  # Only remove our own newly created empty directory.
            except OSError:
                pass
        raise
    result = {'destination': catalog.rel(pairs[0][1])}
    _last_move.clear()
    if op in ('move', 'rename'):
        try:
            parents = {p: p.stat().st_ino for p in {src.parent for src, _ in pairs}}
            stamp = scan([dst for _, dst in pairs])['stamp']
        except (OSError, ValueError):
            return result
        result['undo'] = secrets.token_hex(16)
        _last_move.update(token=result['undo'], stamp=stamp, parents=parents, expires=time.monotonic()+60,
                          pairs=[(catalog.rel(a), catalog.rel(b)) for a, b in pairs])
    return result
