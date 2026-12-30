"""Desktop file import. Move only for native selection or an explicit Windows cut."""
from pathlib import Path
from contextlib import ExitStack
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys


def _picker(folder):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        if folder:
            name = filedialog.askdirectory(parent=root, mustexist=True, title='移动导入文件夹 · 不支持的文件留在原处')
            return [name] if name else []
        return list(filedialog.askopenfilenames(parent=root, title='移动导入 · 文件将从原位置移至知识库'))
    finally:
        root.destroy()


def choose(folder):
    # Tk needs a dedicated main thread. Keep the HTTP server responsive.
    proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()),
                           'folder' if folder else 'files'], capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:
        raise ValueError('无法打开 Windows 文件选择器，请检查 Python 的 Tk 组件')
    return [Path(p) for p in json.loads(proc.stdout)]


def clipboard():
    import win32clipboard
    import win32con
    effect = win32clipboard.RegisterClipboardFormat('Preferred DropEffect')
    win32clipboard.OpenClipboard()
    try:
        if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP):
            return [], False
        paths = [Path(p) for p in win32clipboard.GetClipboardData(win32con.CF_HDROP)]
        # Explorer supplies a little-endian DWORD. Copy may include DROPEFFECT_LINK.
        # Only an unambiguous DROPEFFECT_MOVE authorizes removing the source.
        raw = win32clipboard.GetClipboardData(effect) if win32clipboard.IsClipboardFormatAvailable(effect) else b''
        move = isinstance(raw, bytes) and len(raw) >= 4 and int.from_bytes(raw[:4], 'little') == 2
        return paths, move
    finally:
        win32clipboard.CloseClipboard()


def stamp(p):
    s = p.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _finish_move(src, dest, expected, before):
    """Check both files under Windows sharing locks and remove only the verified handle."""
    import win32con as flags
    import win32file as api

    with ExitStack() as stack:
        def hold(path, access, share=flags.FILE_SHARE_READ):
            h = api.CreateFile(str(path), access, share, None,
                               flags.OPEN_EXISTING, api.FILE_FLAG_OPEN_REPARSE_POINT, None)
            stack.callback(h.Close)
            if api.GetFileInformationByHandle(h)[0] & flags.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('文件已变为链接')
            return h

        target = hold(dest, flags.GENERIC_READ)
        original = hold(src, flags.GENERIC_READ | flags.DELETE)
        if stamp(src) != before:
            raise ValueError('来源已变化')
        def checksum(handle):
            digest = hashlib.sha256()
            while block := api.ReadFile(handle, 1024 * 1024)[1]:
                digest.update(block)
            return digest.hexdigest()

        if checksum(target) != expected or checksum(original) != expected:
            raise ValueError('文件内容已变化')
        for stream in api.GetFileInformationByHandleEx(original, api.FileStreamInfo):
            name = stream['StreamName']
            if name != '::$DATA':
                a = hold(Path(str(src) + name), flags.GENERIC_READ,
                         flags.FILE_SHARE_READ | flags.FILE_SHARE_DELETE)
                b = hold(Path(str(dest) + name), flags.GENERIC_READ)
                if checksum(a) != checksum(b):
                    raise ValueError('文件附加数据已变化')
        # FileDispositionInfo sets delete-on-close for this exact file object.
        api.SetFileInformationByHandle(original, 4, True)


_PARALLEL_BYTES = 16 * 1024 * 1024


def _verify_copy(src, tmp, before):
    """Verify both complete streams. Only overlap reads for a single large local transfer."""
    import source
    import win32file
    if stamp(src) != before:
        raise ValueError('源文件已变化或校验失败')
    if before[2] >= _PARALLEL_BYTES and all(
            win32file.GetDriveType(p.anchor) == win32file.DRIVE_FIXED for p in (src, tmp)):
        from concurrent.futures import ThreadPoolExecutor
        # Do not let a writer replace or edit one stream while the other is still being read.
        with ExitStack() as held:
            for path in (src, tmp):
                handle = win32file.CreateFile(str(path), win32file.GENERIC_READ, win32file.FILE_SHARE_READ,
                                              None, win32file.OPEN_EXISTING, 0, None)
                held.callback(handle.Close)
            with ThreadPoolExecutor(max_workers=1) as pool:
                original = pool.submit(source.digest, src)
                digest = source.digest(tmp)
                matches = original.result() == digest
    else:
        digest = source.digest(tmp)
        matches = source.digest(src) == digest
    if not matches or stamp(src) != before:
        raise ValueError('源文件已变化或校验失败')
    return digest


def transfer(src, dest, move, *, connection=None):
    import catalog
    import source
    from dbcore import DOCS
    suffix = src.suffix.lower()
    if src.name.startswith('~$') or suffix not in source.allowed | catalog.MEDIA | catalog.speech.SIDE:
        raise ValueError('不支持的文件类型')
    if dest.exists():
        raise ValueError('同名文件已存在')
    before = stamp(src)
    if not before[2] or (suffix not in catalog.MEDIA and before[2] > 2**31):
        raise ValueError('文件为空或文档大于 2GB')
    dest.parent.mkdir(parents=True, exist_ok=True)
    catalog.safe(dest)
    if before[2] + 128 * 1024**2 > shutil.disk_usage(dest.parent).free:
        raise ValueError('目标磁盘空间不足')
    tmp = dest.with_name('.' + secrets.token_hex(12) + '.part')
    try:
        # Windows CopyFile preserves named streams (including download provenance).
        import win32file
        win32file.CopyFile(str(src), str(tmp), True)
        if move:
            with tmp.open('r+b') as out:
                os.fsync(out.fileno())
        digest = _verify_copy(src, tmp, before)
        media = catalog.media_v1.probe(tmp) if suffix in catalog.MEDIA else None
        if dest.exists():
            raise ValueError('同名文件已存在')
        tmp.rename(dest)  # Windows refuses to replace an existing file.
    finally:
        tmp.unlink(missing_ok=True)
    if dest.relative_to(DOCS).parts[0] != catalog.INBOX:
        # A shared connection still commits each file before any source removal.
        with (connection() if connection else catalog.connection()) as c:
            name = catalog.rel(dest)
            catalog.record(c, name, name, digest, '手动指定', '本地导入', 'done')
            if media is not None:
                catalog.media_v1.register(c, dest, digest, media)
    if move:
        try:
            _finish_move(src, dest, digest, before)
        except Exception as exc:
            raise ValueError('目标已写入，来源未移除，请核对两处文件：' + str(exc)) from exc


def import_paths(paths, target, move, *, paste=False):
    import catalog
    import documents
    from dbcore import DOCS, ROOT, DATA, MODELS
    if not target:
        raise ValueError('请先进入目标知识库')
    base = catalog.safe(DOCS / target) if target == catalog.INBOX else documents.resolve(target)
    if target == catalog.INBOX:
        base.mkdir(exist_ok=True)
    if not base.is_dir():
        raise ValueError('目标目录不存在')
    errors = []
    count = 0
    shared = None

    def connection():
        nonlocal shared
        if shared is None:
            shared = stack.enter_context(catalog.connection())
        return shared

    def visit(src, dst):
        nonlocal count
        try:
            if src.is_symlink() or src.is_junction():
                raise ValueError('不处理链接')
            if move and any(src.is_relative_to(p) for p in (ROOT, DATA, MODELS, DOCS)):
                raise ValueError('请用资料管理的移动功能整理库内文件，程序目录不能剪切导入')
            catalog.safe(dst)
            if len(dst.relative_to(DOCS).parts) > 24 or src.name.startswith('.'):
                raise ValueError('隐藏项目或目录层级过深')
            if src.is_dir():
                if dst.is_relative_to(src) or DOCS.is_relative_to(src):
                    raise ValueError('不能把目录导入自身或其子目录')
                if dst.exists():
                    raise ValueError('同名目录已存在，未合并')
                children = sorted(src.iterdir(), key=lambda p: p.suffix.lower() not in catalog.speech.SIDE)
                dst.mkdir()
                for child in children:
                    visit(child, dst / child.name)
                if move and not any(src.iterdir()):
                    src.rmdir()
                return
            if not src.is_file():
                raise ValueError('找不到文件')
            transfer(src, dst, move, connection=connection)
            count += 1
        except Exception as exc:
            errors.append(f'{src.name}　{str(exc)[:180]}')
    with ExitStack() as stack:
        for p in paths:
            try:
                if not p.is_absolute() or p == p.parent or p.is_symlink() or p.is_junction():
                    raise ValueError('请选择普通文件或文件夹')
                src = p.resolve(strict=True)
                if src.is_relative_to(DOCS) and (paste or not move) and target != catalog.INBOX:
                    # Reuse the library operation so annotations and subtitles follow.
                    documents.manage(dict(op='move' if move else 'copy', paths=[catalog.rel(src)], target=target), None)
                    count += 1
                else:
                    visit(src, base / src.name)
            except Exception as exc:
                errors.append(f'{p.name}　{str(exc)[:180]}')
    return {'count': count, 'errors': errors}


if __name__ == '__main__':
    print(json.dumps(_picker(sys.argv[1] == 'folder')))
