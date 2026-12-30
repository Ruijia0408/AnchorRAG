"""Single-user LocalRAG desktop console. Per-launch key, loopback only."""
from __future__ import annotations

import atexit
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser

import updater
import components
from dbcore import write_json

if __name__ == '__main__' and (Path(__file__).resolve().parent / 'Background/update-pending.json').exists():
    import msvcrt
    root = Path(__file__).resolve().parent
    from dbcore import BACKGROUND
    with (BACKGROUND / 'sync.lock').open('a+b') as recovery_lock:
        recovery_lock.seek(0)
        msvcrt.locking(recovery_lock.fileno(), msvcrt.LK_LOCK, 1)
        updater.recover(root)
    os.execv(sys.executable, [sys.executable, '-X', 'utf8', *sys.argv])

import psutil

from dbcore import APP_VERSION, BACKGROUND, DB_PATH, DOCS, REPORTS, ROOT, DATA, MODELS, atomic_write, open_db, read_json, table_exists
import catalog
import idle_index as bg
import localvision
import maintenance

BASE = ROOT
DOC = DOCS
STATIC = BASE / 'console'

TOKEN = secrets.token_urlsafe(32)
BOOT = secrets.token_urlsafe(32)
AUTH = threading.Lock()
LOCK = threading.RLock()
IMPORT_LOCK = threading.Lock()
DL_LOCK = threading.Lock()
UPD_LOCK = threading.RLock()
UPDATE_REPO = updater.REPO
UPDATE_TTL = 6 * 3600
_upd_state: dict = {
    'current': APP_VERSION, 'latest': APP_VERSION, 'has_update': False,
    'url': f'https://github.com/{UPDATE_REPO}/releases', 'notes': '', 'checked_at': 0.0, 'error': '',
}

LAST = time.monotonic()
START = LAST
snapshots: dict = {}
manual: dict = {'running': False, 'message': '', 'warnings': []}
fetch_state: dict = {
    'running': False, 'stage': 'idle', 'percent': 0,
    'downloaded': 0, 'total': 0, 'speed': 0, 'eta': 0, 'result': None, 'error': '',
}
dl_state: dict = {
    'running': False, 'stage': 'idle', 'current': '', 'percent': 0.0,
    'downloaded': 0, 'total': 0, 'speed': 0, 'done_count': 0, 'total_count': 0, 'error': '', 'ids': [],
}
dl_cancel = threading.Event()

_RE_HEX64 = re.compile(r'^[a-f0-9]{64}$')
_RE_BAD_SEG = re.compile(r'[<>:"\\|?*\x00-\x1f]')

STATIC_FILES = {
    'index.html', 'studio.js', 'app.js', 'layouts.js', 'theme-boot.js',
    'style.css', 'v6.css', 'icons.js', 'logo.svg',
    'inbox.svg', 'manual.svg', 'manifest.json',
}
MIME_TYPES = {
    'html': 'text/html; charset=utf-8',
    'js': 'application/javascript; charset=utf-8',
    'css': 'text/css; charset=utf-8',
    'svg': 'image/svg+xml',
    'json': 'application/manifest+json; charset=utf-8',
}
CSP_HEADER = (
    "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "connect-src 'self'; img-src 'self' blob: data:; manifest-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

MODEL_CATALOG = [
    {
        'id': 'bge', 'name': 'BGE-M3 语义检索模型', 'tier': '必选', 'size_mb': 560,
        'desc': '本地语义向量检索核心，CPU 即可运行',
    },
    {
        'id': 'rank', 'name': 'BGE-reranker-v2-m3 重排模型', 'tier': '必选', 'size_mb': 560,
        'desc': '检索结果精准重排，大幅提升命中率',
    },
    {
        'id': 'qwen9b', 'name': 'Qwen3.5-9B 视觉模型 (Q4_K_M)', 'tier': '推荐 · 10 GB+ 显存', 'size_mb': 6300,
        'desc': '高精度公式、图表与扫描件转录，12 GB 显存主力',
    },
    {
        'id': 'qwen4b', 'name': 'Qwen3.5-4B 视觉模型 (Q5_K_M)', 'tier': '轻量 · 6–8 GB 显存', 'size_mb': 3400,
        'desc': '轻量级视觉结构提取，适合 6–8 GB 独显笔记本',
    },
    {
        'id': 'vad', 'name': 'Silero VAD 语音检测（可选）', 'tier': '可选 · 音视频', 'size_mb': 2,
        'desc': '本地录音与网课视频语音切分',
    },
    dict(id='llama', name='llama.cpp Vulkan', tier='视觉引擎', desc='选择视觉模型时自动补齐'),
    dict(id='asr', name='Qwen3-ASR 0.6B INT8', tier='可选', desc='本地语音转写，自动补齐 VAD 和 FFmpeg'),
    dict(id='asr_gpu', name='Qwen3-ASR 0.6B Vulkan', tier='可选加速',
         desc='独立 GPU 引擎与 Q8 模型，自动试转，保留 CPU 回退。需要兼容 Vulkan 的显卡'),
    dict(id='ffmpeg', name='FFmpeg + FFprobe', tier='媒体工具', desc='音视频解码与探测'),
]
for item in MODEL_CATALOG:
    item['size_mb'] = round(sum(f[1] for f in components.FILES[item['id']]) / 2**20, 1)
_MODEL_BY_ID = {it['id']: it for it in MODEL_CATALOG}


def digest_id(s: str) -> str:
    return hashlib.sha256(s.encode('utf-8')).hexdigest()[:20]


def rawjson(p: Path, default=None):
    return read_json(p, default)


def rows(file: str, sql: str, args=()) -> list[dict]:
    p = DATA / file
    if not p.exists():
        return []
    with open_db(p, readonly=True, timeout=4.0, row_factory=sqlite3.Row) as c:
        if file == 'knowledge.sqlite':
            if ' from stamp' in sql and not table_exists(c, 'stamp'):
                return []
            if 'from job' in sql and not table_exists(c, 'job'):
                return []
        return [dict(r) for r in c.execute(sql, args)]


def count(file: str, table: str) -> int:
    p = DATA / file
    if not p.exists():
        return 0
    with open_db(p, readonly=True, timeout=4.0) as c:
        if not table_exists(c, table):
            return 0
        return c.execute(f'select count(*) from {table}').fetchone()[0]


def visual_stats() -> dict:
    import structure

    if not DB_PATH.exists():
        return {'total': 0, 'done': 0, 'pending': 0, 'failed': 0, 'risk': 0, 'verified': 0}
    with open_db(DB_PATH, readonly=True, timeout=4.0) as db:
        stats = structure.stats(db)
        pending, covered, _ = _review_pages(db)
        stats.update(review_pending=len(pending), review_covered=len(covered))
        return stats


_watch = None
_watch_root = None
_watch_started = 0.0


def _close_watch():
    global _watch
    if _watch is not None:
        import win32file
        handle, _watch = _watch, None
        win32file.FindCloseChangeNotification(handle)


atexit.register(_close_watch)


def _check_docs():
    """Called under LOCK. Re-arm before scanning so changes during a scan are retained."""
    global _watch, _watch_root, _watch_started
    if sys.platform != 'win32':
        return False
    try:
        import win32con
        import win32event
        import win32file
        import pywintypes
    except ImportError:
        return False
    now = time.monotonic()
    try:
        if _watch is None or _watch_root != DOC or now - _watch_started >= 120:
            _close_watch()
            flags = (win32con.FILE_NOTIFY_CHANGE_FILE_NAME | win32con.FILE_NOTIFY_CHANGE_DIR_NAME |
                     win32con.FILE_NOTIFY_CHANGE_SIZE | win32con.FILE_NOTIFY_CHANGE_LAST_WRITE)
            _watch = win32file.FindFirstChangeNotification(str(DOC), True, flags)
            _watch_root, _watch_started = DOC, now
        elif win32event.WaitForSingleObject(_watch, 0) == win32event.WAIT_TIMEOUT:
            return True
        else:
            win32file.FindNextChangeNotification(_watch)
        snapshots.clear()
        return True
    except (OSError, pywintypes.error):
        _close_watch()
        snapshots.clear()
        return False


def inventory(force: bool = False) -> dict:
    with LOCK:
        watching = _check_docs()
        if not force and 'files' in snapshots and (watching or time.monotonic() - snapshots['time'] < 8):
            return snapshots['files']
        import source
        import usage3

        paths = source.files()
        if paths and all(usage3.is_course(p) for p in paths):
            paths.sort(key=usage3.course_key)
        files = {}
        for p in paths:
            try:
                st = p.stat()
            except OSError:
                continue
            rel = p.relative_to(DOC).as_posix()
            fid = digest_id(rel)
            files[fid] = {
                'id': fid, 'name': p.name, 'path': rel,
                'folder': p.parent.relative_to(DOC).as_posix(),
                'ext': p.suffix[1:].lower(), 'size': st.st_size,
                'mtime': int(st.st_mtime), 'added': st.st_ctime_ns // 1000000,
            }
        snapshots.update(files=files, time=time.monotonic())
        return files


def source_path(fid: str) -> Path:
    x = inventory().get(fid)
    if not x:
        raise ValueError('文件已变动，请刷新资料库')
    p = DOC / x['path']
    if not p.is_file() or not p.resolve().is_relative_to(DOC.resolve()):
        raise ValueError('原件已移动或不可用')
    return p


def index_info() -> dict:
    return {x['path']: x for x in rows('knowledge.sqlite', 'select path,h,warn from stamp')}


def listing() -> list[dict]:
    import source

    meta = index_info()
    out = []
    for x in inventory(True).values():
        p = DOC / x['path']
        st = meta.get(str(p))
        flag = 'pending'
        if st:
            try:
                if st['h'] == source.key(p):
                    flag = 'warn' if st['warn'] else 'ready'
            except OSError:
                pass
        out.append({**x, 'status': flag})
    return out


def sync_busy() -> bool:
    import msvcrt

    p = BACKGROUND / 'sync.lock'
    if not p.exists():
        return False
    try:
        with p.open('r+b') as fh:
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                return False
            except OSError:
                return True
    except OSError:
        return False


def monitor(*, brief=False) -> dict:
    status = bg.get('status.json')
    pid = bg.get('monitor.json').get('pid')
    try:
        live = bool(pid and psutil.pid_exists(pid) and any('idle_index.py' in arg for arg in psutil.Process(pid).cmdline()))
    except psutil.Error:
        live = False
    paused = bg.FLAG.exists()
    busy = bool(manual.get('running')) or sync_busy()
    if status.get('phase') and not psutil.pid_exists(status.get('pid') or -1):
        status = {}
    state = '处理中' if busy else '监视器未运行' if not live else '已手动暂停' if paused else status.get('state', '等待检测')
    if brief:
        return dict(state=state, live=live, paused=paused, busy=busy, info=status)
    return {
        'state': state, 'live': live, 'paused': paused, 'busy': busy,
        'info': status, 'ac': bg.ac(), 'idle': bg.idle(),
        'settings': bg.config(), 'complete': bg.get('complete.json'),
        'backup_error': bg.get('backup-result.json').get('error', ''),
        'warnings': bg.get('warnings.json').get('warnings', []),
    }


def jobs() -> list[dict]:
    out = rows(
        'knowledge.sqlite',
        """select job.id,goal,mode,scope,created,count(n) as total,
           sum(case when uid is not null then 1 else 0 end) prepared,
           sum(case when card is not null then 1 else 0 end) written,
           sum(case when checked=1 then 1 else 0 end) checked,
           sum(case when alias is not null then 1 else 0 end) duplicates,
           sum(case when review=1 and checked=0 then 1 else 0 end) remaining
           from job left join unit on job.id=unit.j group by job.id order by created desc""",
    )
    for x in out:
        f = REPORTS / x['id']
        x['reports'] = [name for name in ('精修讲义.md', '结构速查.md', '报告.md', '进度.md', '覆盖检查.json') if (f / name).is_file()]
    return out


def sync_moved() -> None:
    if not DB_PATH.exists() or not DOC.is_dir():
        return
    import documents
    if sync_busy():
        return
    try:
        with documents.exclusive(), open_db(DB_PATH, timeout=1.5) as c:
            documents.recover_moves(c)
            if catalog.reconcile(c):
                snapshots.clear()
    except (sqlite3.OperationalError, documents.IndexBusy):
        pass


def _item_installed(item: dict) -> bool:
    return components.installed(item['id'])


def _rec_vision_id(prof: dict) -> str:
    return 'qwen9b' if prof['recommended'] == '9B' else 'qwen4b' if prof['recommended'] == '4B' else ''


def need_model_setup(prof: dict | None = None) -> bool:
    if (BACKGROUND / 'setup-dismissed.txt').is_file():
        return False
    return not count('knowledge.sqlite', 'origin') or not all(components.installed(k) for k in ('bge','rank'))


def dl_snapshot() -> dict:
    with DL_LOCK:
        return dict(dl_state)


def model_catalog() -> dict:
    import asr_vulkan
    prof = localvision.hardware_profile()
    rec_v = _rec_vision_id(prof)
    items = [
        {
            'id': it['id'], 'name': it['name'], 'tier': it['tier'], 'size_mb': it['size_mb'],
            'desc': it['desc'], 'installed': _item_installed(it),
            'recommended': it['id'] in ('bge', 'rank') or it['id'] == rec_v or
                           (it['id'] == 'asr_gpu' and asr_vulkan.recommended()),
            'required': it['id'] in ('bge', 'rank'),
        }
        for it in MODEL_CATALOG
    ]
    return {'profile': prof, 'items': items, 'data': str(DATA), 'models': str(MODELS),
            'existing': bool(count('knowledge.sqlite', 'origin')), 'free': shutil.disk_usage(next(p for p in (MODELS, *MODELS.parents) if p.exists())).free, 'download': dl_snapshot(), 'need_setup': need_model_setup(prof)}


def _dl_worker(ids, mirror):
    import components
    import setup_probe

    sizes = {f[0]: f[1] for k in ids for f in components.FILES[k]}
    counts = dict.fromkeys(sizes, 0)
    started = time.monotonic()
    transferred = 0

    def report(spec, count, delta):
        nonlocal transferred
        transferred += delta
        counts[spec[0]] = count
        with DL_LOCK:
            dl_state.update(current=spec[0], total=spec[1], downloaded=count,
                            speed=int(transferred / max(.1, time.monotonic()-started)),
                            percent=min(99.9, round(100*sum(counts.values())/sum(sizes.values()), 1)))

    try:
        if set(ids) & {'asr', 'asr_gpu'}:
            import asr_runtime

            def runtime_status(name):
                with DL_LOCK:
                    dl_state.update(current='语音运行组件 · ' + name, speed=0)

            asr_runtime.prepare(dl_cancel, runtime_status)
        for k in ids:
            components.prepare(k, mirror, dl_cancel, report)
        message = '所选组件已就绪'
        if 'asr_gpu' in ids:
            import align_dml
            try:
                align_dml.install(dl_cancel, runtime_status)
            except InterruptedError:
                raise
            except Exception:
                message += '，逐词对齐加速组件未安装，将使用 CPU'
        if all(components.installed(k) for k in ('bge', 'rank')) and set(ids) & {'bge', 'rank'}:
            with DL_LOCK:
                dl_state.update(current='正在验证示例文档索引与检索', speed=0)
            message = setup_probe.check(MODELS)
            atomic_write(BACKGROUND / 'setup-dismissed.txt', b'1')
        with DL_LOCK:
            dl_state.update(running=False, stage='done', percent=100, speed=0, message=message)
    except InterruptedError:
        with DL_LOCK:
            dl_state.update(running=False, stage='cancelled', speed=0)
    except Exception as exc:
        with DL_LOCK:
            dl_state.update(running=False, stage='error', speed=0, error=str(exc)[:450])


def start_download(ids, mirror=True):
    clean = list(dict.fromkeys(k for k in (ids or []) if k in _MODEL_BY_ID))
    if not clean:
        raise ValueError('请先选择组件')
    if 'asr_gpu' in clean and 'asr' not in clean and not components.installed('asr'):
        clean.insert(0, 'asr')
    for dep in (['llama'] if set(clean) & {'qwen4b','qwen9b'} else []) + (['vad','ffmpeg'] if set(clean) & {'asr', 'asr_gpu'} else []):
        if dep not in clean and not components.installed(dep):
            clean.insert(0, dep)
    with DL_LOCK:
        if dl_state['running']:
            return dict(dl_state)
        dl_cancel.clear()
        dl_state.update(running=True, stage='running', current='准备校验', percent=0, speed=0,
                        downloaded=0, total=0, error='', message='', ids=clean)
        threading.Thread(target=_dl_worker, args=(clean, bool(mirror)), daemon=True).start()
        return dict(dl_state)


def cancel_download() -> dict:
    dl_cancel.set()
    return dl_snapshot()


def _parse_ver(s: str) -> tuple[int, ...]:
    return updater.version(s.removeprefix('v'))


UPDATE_PREFS = BACKGROUND / 'update-mode.json'
MODES = ('off', 'notify', 'auto')
UPDATE_JOB = threading.Lock()
_upd_state.update(mode=read_json(UPDATE_PREFS).get('mode', 'notify'), stage='idle',
                  message='', development=(BASE / '.git').exists())


def update_snapshot() -> dict:
    with UPD_LOCK:
        return dict(_upd_state)


def _status(stage, message='', **fields):
    with UPD_LOCK:
        _upd_state.update(stage=stage, message=message, **fields)


def _check():
    _status('checking', '正在检查更新…')
    latest = updater.latest_release()
    notes = ''
    available = _parse_ver(latest) > _parse_ver(APP_VERSION)
    if available:
        try:
            req = f'https://raw.githubusercontent.com/{UPDATE_REPO}/v{latest}/CHANGELOG.md'
            with urllib.request.urlopen(req, timeout=5) as resp:
                cl = resp.read(65536).decode('utf-8', errors='ignore')
            match = re.search(rf'## \[{re.escape(latest)}\][^\n]*\n(.*?)(?=\n## \[|\Z)', cl, re.S)
            if match:
                notes = match.group(1).strip()[:1200]
        except OSError:
            pass
    _status('idle', latest=latest, has_update=available, notes=notes, checked_at=time.time(),
            error='', url=f'{updater.RELEASES}/tag/v{latest}')


BACKUP_JOB = threading.Lock()


def _backup(restore_id=None, weekly=False):
    import msvcrt

    if not BACKUP_JOB.acquire(blocking=False):
        raise ValueError('正在执行其他备份任务')
    try:
        with (BACKGROUND / 'backup.lock').open('a+b') as handle:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ValueError('另一管理中心正在备份') from exc
            if weekly and not maintenance.backup_status(DATA)['due']:
                return
            return maintenance.snapshot(DATA, restore_id, weekly)
    finally:
        BACKUP_JOB.release()


def weekly_backup():
    try:
        plan = maintenance.backup_status(DATA)
        if plan['weekly'] and plan['full']:
            bg.write('backup-result.json', {'error': '每周备份已满 3 份，请移走旧备份'})
        elif plan['due'] and DB_PATH.is_file():
            if _backup(weekly=True):
                bg.write('backup-result.json', {'error': ''})
    except Exception as exc:
        bg.write('backup-result.json', {'error': str(exc)[:160]})


def maintenance_action(action, d):
    if action in ('diagnose', 'exportDiagnostics'):
        try:
            visual = visual_stats()
        except sqlite3.Error:
            visual = {}
        report = maintenance.diagnostics(DATA, machine()['models'], visual)
        if action == 'exportDiagnostics':
            return {'file': maintenance.export(DATA, report)}
        return report
    if action == 'backupMode':
        if type(d.get('weekly')) is not bool:
            raise ValueError('无效的自动备份设置')
        bg.write('backup-mode.json', {'weekly': d['weekly']})
        bg.write('backup-result.json', {'error': ''})
    if action == 'backupNow':
        _backup()
        bg.write('backup-result.json', {'error': ''})
    if action == 'restoreCopy':
        if not d.get('id'):
            raise ValueError('请选择已有备份')
        return {'folder': _backup(d['id'])}
    return dict(maintenance.backup_status(DATA), running=BACKUP_JOB.locked(),
                error=bg.get('backup-result.json').get('error', ''))


def _busy():
    return BACKUP_JOB.locked() or manual['running'] or dl_snapshot()['running'] or fetch_state['running'] or IMPORT_LOCK.locked()


def _install(latest, automatic):
    import msvcrt
    _status('downloading', f'正在下载并校验 v{latest}…')
    new = updater.archive(latest)
    old = updater.installed_files(BASE, APP_VERSION)
    with (BACKGROUND / 'sync.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            _status('waiting', '索引忙，等待空闲后继续')
            return
        with UPD_LOCK:
            if automatic and _upd_state['mode'] != 'auto':
                _status('idle')
                return
            if _busy():
                _status('waiting', '等待当前任务完成')
                return
            _status('installing', '正在备份并安装，请勿关闭…')
        updater.apply(BASE, APP_VERSION, latest, old, new)
    _status('installed', f'已安装 v{latest}，请重启管理中心和 MCP 客户端', has_update=False)


def _run_update(action):
    try:
        state = update_snapshot()
        if action == 'check' or time.time() - state['checked_at'] >= UPDATE_TTL:
            _check()
        state = update_snapshot()
        automatic = action != 'install' and not state.get('requested')
        if not state['has_update']:
            _status('idle', requested=False)
        if state['has_update'] and not state['development'] and (not automatic or state['mode'] == 'auto'):
            if _busy() or sync_busy():
                _status('waiting', '等待当前任务完成')
            else:
                _install(state['latest'], automatic)
    except Exception as exc:
        _status('error', error=str(exc)[:220], checked_at=time.time(), requested=False)
    finally:
        UPDATE_JOB.release()


def schedule_update(action='timer'):
    with UPD_LOCK:
        s = _upd_state
        if s['stage'] == 'installed' or UPDATE_JOB.locked():
            return update_snapshot()
        if action == 'timer' and s['stage'] != 'waiting':
            if s['mode'] == 'off' or time.time() - s['checked_at'] < UPDATE_TTL:
                return update_snapshot()
        if action == 'install':
            if s['development'] or not s['has_update']:
                raise ValueError('没有可安装的正式版本')
            s['requested'] = True
        if action == 'timer' and s['stage'] == 'waiting' and (_busy() or sync_busy()):
            return update_snapshot()
        UPDATE_JOB.acquire()
        s.update(stage='checking', message='正在检查更新…', error='')
        threading.Thread(target=_run_update, args=(action,), daemon=True).start()
        return update_snapshot()


def change_update_mode(mode):
    if mode not in MODES:
        raise ValueError('无效的更新设置')
    with UPD_LOCK:
        if _upd_state['development'] and mode == 'auto':
            raise ValueError('Git 开发目录请使用 Git 更新')
        write_json(UPDATE_PREFS, {'mode': mode})
        _upd_state.update(mode=mode)
        if _upd_state['stage'] == 'waiting' and not _upd_state.get('requested'):
            _status('idle')
    return schedule_update('check') if mode != 'off' else update_snapshot()


def _list_subdirs() -> list[str]:
    if not DOC.is_dir():
        return []
    out = []
    for d in DOC.rglob('*'):
        if not d.is_dir() or d.name.startswith('.'):
            continue
        rel = d.relative_to(DOC).as_posix()
        top = rel.split('/', 1)[0]
        if top.casefold() == catalog.INBOX.casefold():
            continue
        out.append(rel)
    out.sort()
    return out


def overview() -> dict:
    import documents
    move_warning = ''
    with LOCK:
        try:
            sync_moved()
        except documents.MoveConflict as exc:
            move_warning = str(exc)
    import library3

    data = listing()
    import material_notes
    with catalog.connection() as conn:
        note_previews = material_notes.previews(conn)
    dashboard = catalog.dashboard(data)
    for item in dashboard['media']:
        try:
            item['mtime'] = int((DOC / item['path']).stat().st_mtime)
        except OSError:
            item['mtime'] = 0
    prof = localvision.hardware_profile()
    return {
        'version': APP_VERSION,
        'update': update_snapshot(),
        'dirs': _list_subdirs(),
        'notePreviews': note_previews,
        'moveWarning': move_warning,
        'catalog': dashboard,
        'model': localvision.configured_model(),
        'model_active': localvision.default_model(),
        'profile': prof,
        'need_setup': need_model_setup(prof),
        'download': dl_snapshot(),
        'style': library3.load_style(),
        'files': data,
        'visual': visual_stats(),
        'monitor': monitor(),
        'memory': count('Memory/records.sqlite', 'records'),
        'experience': count('Experience/records.sqlite', 'records'),
        'jobs': jobs(),
        'chunks': count('knowledge.sqlite', 'origin') + count('knowledge.sqlite', 'branch'),
        'root': str(DATA),
    }


def machine() -> dict:
    import asr_policy
    specs = [
        ('asr_gpu', 'Qwen3-ASR Vulkan', '独立 GPU 转写组件'),
        ('asr', 'Qwen3-ASR', '音视频转写 · INT8（可选）'),
        ('bge', 'BGE-M3', '语义向量'),
        ('rank', 'BGE-reranker-v2-m3', '相关性重排'),
        ('qwen4b', 'Qwen3.5-4B', '视觉结构提取 · Q5_K_M（可选）'),
        ('qwen9b', 'Qwen3.5-9B', '整页结构与复查 · Q4_K_M'),
    ]
    result = []
    for key, name, desc in specs:
        vision = key.startswith('qwen')
        ok = components.installed(key) and (not vision or localvision.has_engine())
        result.append(dict(name=name, desc=desc, device='GPU' if vision or key == 'asr_gpu' else 'CPU', ok=ok))
    gpu = None
    try:
        smi = Path(os.environ['SystemRoot']) / 'System32/nvidia-smi.exe'
        raw = subprocess.check_output(
            [str(smi), '--query-gpu=name,utilization.gpu,memory.used,memory.total', '--format=csv,noheader,nounits'],
            timeout=5, creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL,
        ).decode().splitlines()[0].split(',')
        gpu = {'name': raw[0], 'percent': int(raw[1]), 'used': int(raw[2]), 'total': int(raw[3])}
    except Exception:
        pass
    if not gpu:
        try:
            import asr_vulkan
            if asr_vulkan.EXE.exists():
                cards = [d for d in asr_vulkan.devices() if d['kind'] == 'gpu']
                if cards:
                    card = max(cards, key=lambda d: d['memory_free'])
                    gpu = dict(name=card['description'], total=card['memory_total'] // 2**20,
                               used=max(0, card['memory_total'] - card['memory_free']) // 2**20)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            pass
    ram = psutil.virtual_memory()
    disk = psutil.disk_usage(str(DATA))
    return {
        'models': result, 'profile': localvision.hardware_profile(),
        'model_pref': localvision.configured_model(), 'model_active': localvision.default_model(),
        'download': dl_snapshot(), 'cpu': psutil.cpu_percent(0.2),
        'ram': ram.percent, 'disk': disk.percent, 'free': disk.free,
        'gpu': gpu, 'monitor': monitor(),
        'cpu_sensor': asr_policy.sensor(),
        'alignment_status': read_json(BACKGROUND / 'alignment-status.json'),
        'asr_status': read_json(BACKGROUND / 'asr-status.json'),
    }


def preview(data: dict) -> bytes:
    from PIL import Image, ImageOps
    import source
    from source import images

    p = source_path(data['id'])
    if data.get('expectedHash') and source.key(p) != data['expectedHash']:
        raise ValueError('文件已修改，请重新打开预览')
    small = bool(data.get('small'))
    edge = 480 if small else 1900
    if p.suffix.lower() in images:
        with Image.open(p) as im:
            im.draft('RGB', (edge, edge))
            im.thumbnail((edge, edge))
            img = ImageOps.exif_transpose(im).convert('RGB')
    elif p.suffix.lower() in ('.pdf', '.docx', '.pptx'):
        import pages3

        with LOCK:
            img = Image.open(io.BytesIO(pages3.display(p, int(data.get('page', 1)), edge))).convert('RGB')
    else:
        raise ValueError('这类文件仅支持文本预览')
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=84 if small else 92)
    return buf.getvalue()


def reading_page(data):
    # Keep only hashes and page numbers, scoped to the active library.
    with LOCK:
        h = data['hash']
        if not isinstance(h, str) or not _RE_HEX64.fullmatch(h):
            raise ValueError('资料标识无效')
        path = BACKGROUND / 'reading-pages.json'
        pages = read_json(path)
        if not isinstance(pages, dict):
            pages = {}
        if 'page' in data:
            page = max(1, int(data['page']))
            if pages.get(h) != page:
                pages.pop(h, None)
                pages[h] = page
                write_json(path, dict(list(pages.items())[-1000:]))
        page = pages.get(h)
        return page if isinstance(page, int) and page > 0 else 1


def info(data: dict) -> dict:
    import pages3 as pg
    import structure

    p = source_path(data['id'])
    page = max(1, int(data.get('page', 1)))
    with LOCK:
        total = pg.length(p)
        vis = pg.visual(p)
        if data.get('resume'):
            page = min(total, reading_page({'hash': pg.key(p)}))
        if page > total:
            raise ValueError('超出页数')
        h = pg.key(p)
        if data.get('expectedHash') and h != data['expectedHash']:
            raise ValueError('文件已修改，请重新打开预览')
        r = {'total': total, 'visual': vis, 'page': page, 'text': '', 'processed': False, 'h': h, 'outline': structure.get_details(p, h, page)}
        if not vis:
            r.update(text=pg.split_text(p)[page - 1], processed=True)
        else:
            meta = pg.store / f'{h}-{p.suffix.lower()}-{page}.r3'
            if data.get('extract'):
                item = pg.extract(p, page)
                if item.get('error'):
                    raise ValueError(item['error'])
                value = item['text']
                if pg.needs_vision(item) and not (r['outline'] or {}).get('body'):
                    with pg.Batch() as b:
                        value = pg.first_pass(p, page, item['uid'], b)
                        if not value:
                            raise ValueError(' '.join(b.errors) or '本机千问未能识别整页')
                        r['preview'] = True
                r.update(text=value, processed=True)
            elif (evidence := structure.lookup(p, h, page)):
                r.update(text=evidence['text'], processed=True)
            elif meta.exists():
                uid = meta.read_text().strip()
                if _RE_HEX64.fullmatch(uid):
                    item = rawjson(pg.store / f'{uid}.base')
                    if item and item.get('text'):
                        r.update(text=item['text'], processed=True)
        return r


def index_run(retry=False) -> None:
    def gate(p, n, t, pg):
        if bg.FLAG.exists():
            raise InterruptedError('用户已暂停')
        if t or pg:
            gate.progress(getattr(gate, 'phase', '资料处理'), p, n, t, pg)

    gate.progress = bg.Progress(manual)
    gate.progress.stage('准备处理')
    try:
        import rag

        with open_db(DB_PATH, timeout=30.0) as c:
            warnings = rag.sync(c, gate=gate, vision=True, retry=retry)
            gate.progress.stage('检查处理结果')
            checked = bg.quality(c, gate)
            bg.write('quality.json', checked)
            bg.write('warnings.json', {'warnings': warnings})
            import structure
            stats = structure.stats(c)
        failed = stats['failed'] + stats.get('checks', {}).get('failed', 0)
        manual.update(message=f'本轮结束，仍有 {failed} 页失败' if failed else '索引更新完成', warnings=warnings)
    except InterruptedError as exc:
        manual.update(message=str(exc))
    except Exception as exc:
        manual.update(message='更新失败', warnings=[str(exc)])
    finally:
        manual.update(running=False)


def stamp() -> list[str]:
    sig = [
        str(p.stat().st_mtime_ns) if p.exists() else ''
        for p in (DB_PATH, DATA / 'knowledge.sqlite-wal', DOC / catalog.INBOX, DOC)
    ]
    with LOCK:
        watching = _check_docs()
        if DOC.is_dir():
            if not watching or 'folders' not in snapshots:
                dirs = sorted((str(d.relative_to(DOC)), d.stat().st_mtime_ns)
                              for d in DOC.rglob('*') if d.is_dir() and not d.name.startswith('.'))
                snapshots['folders'] = hashlib.md5(repr(dirs).encode()).hexdigest()[:12]
            sig.append(snapshots['folders'])
    return sig


def _review_pages(db):
    """Keep raw OCR flags separate from outstanding same-version document checks."""
    pending, covered, files = {}, {}, {}
    if not all(table_exists(db, t) for t in ('source_page','outline','second_pass')):
        return pending, covered, 0

    def local(path):
        if path not in files:
            p = Path(path)
            files[path] = p.relative_to(DOC).as_posix() if (
                p.is_relative_to(DOC) and p.is_file() and p.resolve().is_relative_to(DOC.resolve())) else None
        return files[path]

    for path, page, uid, h, state, reason, audit, flags, ts, updated in db.execute("""
        select sp.path,sp.page,sp.uid,sp.h,o.state,o.reason,s.state,s.flags,s.ts,o.updated
        from source_page sp join outline o using(uid)
        left join second_pass s on s.uid=sp.uid and s.version=o.updated
        where sp.visual=1 and (o.state='failed' or (o.state='candidate' and s.state in ('risk','failed')))
    """):
        rel = local(path)
        if not rel:
            continue
        if state == 'failed':
            kind, msg = 'extract_failed', reason or '视觉提取失败'
        elif audit == 'failed':
            kind, msg = 'audit_failed', flags or '核验异常'
        else:
            kind, msg = 'risk', flags or '机器识别疑点'
        pending[rel,page] = (kind, msg, uid, h, max(ts or 0, (updated or 0)/1_000_000))
    raw = len(pending)
    if not all(table_exists(db, t) for t in ('unit','job','summary_depth','course_final')):
        return pending, covered, raw

    import course5
    import source
    valid, hashes, seen = {}, {}, set()
    for name, page, h, uid, job, checked, review, strict, doubts, sig, created, indexed in db.execute("""
        select u.name,u.page,u.h,u.uid,u.j,u.checked,u.review,coalesce(d.tier,j.mode)='strict',
               json_extract(u.card,'$.doubts'),f.signature,f.created,sp.uid
        from unit u join job j on j.id=u.j
        left join course_final f on f.j=u.j
        left join summary_depth d on d.j=u.j and d.n=u.n
        left join source_page sp on sp.path=?||u.name and sp.page=u.page and sp.h=u.h
        where u.card is not null and u.route='image' and u.reuse=0 and u.alias is null
        order by u.rowid desc
    """, (str(DOC)+os.sep,)):
        if (name,h,page) in seen:
            continue
        seen.add((name,h,page))
        if not sig or not checked or not uid or (indexed and uid!=indexed):
            continue
        path = DOC / name
        rel = local(str(path))
        if not rel:
            continue
        if name not in hashes:
            try:
                hashes[name] = source.key(path)
            except OSError:
                hashes[name] = None
        if hashes[name]!=h:
            continue
        if job not in valid:
            valid[job] = course5.signature(db,job)==sig
        if not valid[job]:
            continue
        k = rel,page
        flag = pending.get(k)
        if flag and (flag[2]!=uid or flag[3]!=h or flag[0]!='risk'):
            continue
        if (doubts or '').strip():
            pending[k] = ('doubt', doubts, uid, h, created)
        elif strict and review and flag and created and created>=flag[4]:
            covered[k] = pending.pop(k)
    return pending, covered, raw


def _quality_report() -> dict:
    data = bg.get('quality.json')
    items: dict[str, dict] = {}
    pending, covered, raw = {}, {}, 0
    if DB_PATH.exists():
        with open_db(DB_PATH, readonly=True, timeout=4.0) as db:
            pending, covered, raw = _review_pages(db)
    for records, field in ((pending,'pages'),(covered,'covered')):
        for (rel,page), (kind,reason,*_) in sorted(records.items()):
            bucket = items.setdefault(rel, {'id': digest_id(rel), 'file': rel, 'failed': 0, 'risk': 0,
                                            'pages': [], 'covered': []})
            if field=='pages':
                bucket['risk' if kind in ('risk','doubt') else 'failed'] += 1
            bucket[field].append({'page': page, 'kind': kind, 'reason': reason[:500]})
    data.update(machine_total=raw, covered_total=len(covered),
                card_doubts=sum(v[0]=='doubt' for v in pending.values()))
    groups = sorted(items.values(), key=lambda x: (-(x['failed'] + x['risk']), x['file']))
    data.update(
        live_groups=groups,
        live_total=sum(g['failed'] + g['risk'] for g in groups),
        live_failed=sum(g['failed'] for g in groups),
        live_risk=sum(g['risk'] for g in groups),
        live_at=time.strftime('%Y-%m-%d %H:%M:%S'),
    )
    return data


def start_fetch(d: dict) -> dict:
    import media_fetch

    with LOCK:
        if fetch_state['running']:
            raise ValueError('已有视频正在下载，请等待当前任务完成')
        url = media_fetch.check_url(d.get('url', ''))
        shelf = str(d.get('shelf') or '').strip()
        subfolder = str(d.get('subfolder') or '').strip()
        quality = str(d.get('quality') or '720p').strip()
        subtitles = bool(d.get('subtitles', True))
        media_fetch.resolve_target(shelf, subfolder)
        fetch_state.update(running=True, stage='probing', percent=0, downloaded=0, total=0, speed=0, eta=0, result=None, error='', url=url)

    def _run():
        try:
            res = media_fetch.download_url(url, shelf, quality=quality, subtitles=subtitles, subfolder=subfolder, on_progress=fetch_state.update)
            with LOCK:
                snapshots.clear()
            fetch_state.update(running=False, stage='done', percent=100, result=res, error='')
        except Exception as exc:
            fetch_state.update(running=False, stage='error', error=str(exc)[:260])

    threading.Thread(target=_run, daemon=True).start()
    return dict(fetch_state)


def purge_removed() -> dict:
    import documents
    with documents.exclusive():
        return _purge_locked()


def _purge_locked():
    import documents
    import source
    import structure

    if not DB_PATH.exists():
        return {'doc_rows': 0, 'media_rows': 0, 'disk_files': 0, 'freed_bytes': 0}

    doc_rows = media_rows = disk_files = freed_bytes = 0
    with open_db(DB_PATH, timeout=30.0) as c:
        documents.recover_moves(c)
        catalog.reconcile(c)
        tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}

        def drop(sql: str) -> int:
            cur = c.execute(sql)
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

        with c:
            if 'source_page' in tables:
                for tbl in ('outline', 'node', 'branch', 'evidence', 'second_pass', 'ink'):
                    if tbl in tables:
                        sql = f'delete from {tbl} where not exists(select 1 from source_page where source_page.uid={tbl}.uid)'
                        if 'unit' in tables:
                            sql += f' and not exists(select 1 from unit where unit.uid={tbl}.uid)'
                        doc_rows += drop(sql)
            before_vec = c.execute('select count(*) from vec').fetchone()[0] if 'vec' in tables else 0
            structure.prune(c)
            if 'vec' in tables:
                doc_rows += max(0, before_vec - c.execute('select count(*) from vec').fetchone()[0])
            if 'media_info' in tables and 'speech_link' in tables:
                media_rows += drop('delete from speech_link where not exists(select 1 from media_info where media_info.path=speech_link.path)')
            if 'speech_link' in tables:
                for tbl in ('speech_job', 'speech_part', 'vad_span', 'word_time'):
                    if tbl in tables:
                        media_rows += drop(f'delete from {tbl} where not exists(select 1 from speech_link where speech_link.job={tbl}.job)')
            if 'video_job' in tables and 'media_info' in tables:
                media_rows += drop('delete from video_job where not exists(select 1 from media_info where media_info.h=video_job.h)')
            if 'video_job' in tables:
                for tbl in ('video_event', 'video_pick'):
                    if tbl in tables:
                        media_rows += drop(f'delete from {tbl} where not exists(select 1 from video_job where video_job.id={tbl}.job)')
            if 'video_event' in tables:
                for tbl in ('video_fact', 'video_history'):
                    if tbl in tables:
                        media_rows += drop(f'delete from {tbl} where not exists(select 1 from video_event where video_event.frame={tbl}.frame)')
        live_h = {r[0] for r in c.execute('select distinct h from stamp')} if 'stamp' in tables else set()
        if 'unit' in tables:
            live_h.update(r[0] for r in c.execute('select distinct h from unit'))
        live_frames = {r[0] for r in c.execute('select distinct frame from video_event')} if 'video_event' in tables else set()
        try:
            c.execute('pragma wal_checkpoint(TRUNCATE)')
        except sqlite3.OperationalError:
            pass

    arch = source.cache

    def _rm(fp: Path) -> None:
        nonlocal disk_files, freed_bytes
        try:
            if arch.is_junction() or arch.is_symlink() or fp.resolve() != fp:
                return
            sz = fp.stat().st_size
            fp.unlink()
            disk_files += 1
            freed_bytes += sz
        except OSError:
            pass

    vdir = arch / 'VideoV3'
    if 'video_event' in tables and vdir.is_dir():
        for fp in vdir.rglob('*.png'):
            if _RE_HEX64.match(fp.stem) and fp.stem not in live_frames:
                _rm(fp)
    d3 = arch / 'v3'
    if 'stamp' in tables and d3.is_dir():
        for fp in d3.iterdir():
            if fp.is_file() and len(fp.name) > 65 and fp.name[64] == '-' and _RE_HEX64.match(fp.name[:64]) and fp.name[:64] not in live_h:
                _rm(fp)
    if 'stamp' in tables and arch.is_dir():
        for fp in arch.glob('*.pdf'):
            if _RE_HEX64.match(fp.stem) and fp.stem not in live_h:
                _rm(fp)
    snapshots.clear()
    return {'doc_rows': doc_rows, 'media_rows': media_rows, 'disk_files': disk_files, 'freed_bytes': freed_bytes}


def _handle_video_frame(d: dict) -> bytes:
    import video3

    p = catalog.safe(DOC / d['path'])
    st = p.stat()
    with catalog.connection() as c:
        row = c.execute('select h from media_info where path=? and bytes=? and mtime=?', (str(p), st.st_size, st.st_mtime_ns)).fetchone()
        if not row or catalog.key(p) != row[0]:
            raise ValueError('视频已变更')
        frame = c.execute('select frame from video_event where job=? and t=?', (video3.key(row[0]), int(d['time']))).fetchone()
        if not frame:
            raise ValueError('未找到画面')
        return video3.image_path(frame[0]).read_bytes()


def _handle_model(d: dict) -> dict:
    choice = d.get('model')
    if choice not in ('auto', '4B', '9B', 'off'):
        raise ValueError('模型选项无效')
    if choice == '9B' and not localvision.available():
        raise ValueError('尚未下载 Qwen3.5-9B，请先在模型管理中下载')
    if choice == '4B' and not localvision.has_4b():
        raise ValueError('尚未下载 Qwen3.5-4B，请先在模型管理中下载')
    atomic_write(BACKGROUND / 'vision-model.txt', choice.encode('utf-8'))
    return {'model': localvision.configured_model(), 'model_active': localvision.default_model()}


def _handle_theme(d: dict) -> dict:
    dark = bool(d.get('dark'))
    try:
        BACKGROUND.mkdir(exist_ok=True)
        (BACKGROUND / 'theme.txt').write_text('dark' if dark else 'light', 'utf-8')
    except OSError:
        pass
    _tint_window(dark)
    return {'ok': True, 'dark': dark}


def _handle_settings(d: dict) -> dict:
    limits = {'idle_seconds': (30, 3600), 'cpu_percent': (5, 95), 'gpu_percent': (5, 95), 'minimum_free_mb': (256, 16384)}
    cfg = bg.config()
    for k, (low, high) in limits.items():
        n = int(d[k])
        if not low <= n <= high:
            raise ValueError('设置超出范围')
        cfg[k] = n
    with LOCK:
        bg.write('settings.json', cfg)
    return cfg


def _handle_index(_d: dict) -> dict:
    with LOCK:
        if manual['running'] or (monitor()['live'] and bg.get('status.json').get('state', '').startswith(('正在', '准备本地索引'))):
            raise ValueError('已有索引任务正在运行')
        if bg.FLAG.exists():
            raise ValueError('请先恢复后台处理')
        manual.update(running=True, message='正在更新', current=0, total=0, file='', warnings=[],
                      phase='准备处理', page=0, pages=0, step='', started=time.time(), updated=time.time())
        threading.Thread(target=index_run, args=(_d.get('retry') is True,), daemon=True).start()
    return manual.copy()


def _send_to_recycle_bin(path: Path) -> None:
    """Require the Windows recycle operation, never retry as permanent deletion."""
    import pythoncom
    from win32com.server.exception import COMException
    from win32com.server.policy import DefaultPolicy
    from win32com.shell import shell, shellcon

    class RecycleOnly:
        _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
        _public_methods_ = ['PreDeleteItem', 'PostDeleteItem', 'UpdateProgress',
                            'StartOperations', 'FinishOperations', 'ResetTimer',
                            'PauseTimer', 'ResumeTimer']

        def PreDeleteItem(self, flags, item):
            if not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE:
                raise COMException(desc='无法使用回收站，已取消', scode=-2147467260)

        def PostDeleteItem(self, *args):
            pass

        UpdateProgress = StartOperations = FinishOperations = PostDeleteItem
        ResetTimer = PauseTimer = ResumeTimer = PostDeleteItem

    pythoncom.CoInitialize()
    try:
        op = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL,
                                       shell.IID_IFileOperation)
        recycle_on_delete = 0x00080000
        op.SetOperationFlags(recycle_on_delete | shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOERRORUI |
                             shellcon.FOFX_EARLYFAILURE | shellcon.FOF_NOCONFIRMATION |
                             shellcon.FOF_SILENT | shellcon.FOF_WANTNUKEWARNING)
        sink = pythoncom.WrapObject(DefaultPolicy(RecycleOnly()), shell.IID_IFileOperationProgressSink,
                                    pythoncom.IID_IUnknown)
        for p in path if isinstance(path, list) else [path]:
            item = shell.SHCreateItemFromParsingName(str(catalog.safe(p)), None, shell.IID_IShellItem)
            op.DeleteItem(item, sink)
        op.PerformOperations()
        if op.GetAnyOperationsAborted():
            raise OSError('移入回收站未完成，请刷新确认')
    finally:
        pythoncom.CoUninitialize()


def _clean_rel_parts(raw: str) -> list[str]:
    parts = [x.strip() for x in (raw or '').replace('\\', '/').split('/') if x.strip()]
    if len(parts) > 12:
        raise ValueError('目录层级过深')
    for part in parts:
        if part in ('.', '..') or part.endswith('.') or _RE_BAD_SEG.search(part) or catalog.reserved(part):
            raise ValueError(f'目录或文件名无效：{part}')
    return parts


def _handle_mkdir(d: dict) -> dict:
    parent_parts = _clean_rel_parts(str(d.get('parent') or ''))
    name_parts = _clean_rel_parts(str(d.get('name') or ''))
    if not parent_parts or parent_parts[0] not in catalog.shelves():
        raise ValueError('请先进入某个知识库后再新建子目录')
    if len(name_parts) != 1:
        raise ValueError('请输入单个有效的文件夹名称')
    target = catalog.safe(DOC.joinpath(*parent_parts, name_parts[0]))
    if target.exists():
        raise ValueError('同名文件夹或文件已存在')
    target.mkdir(parents=True, exist_ok=False)
    snapshots.clear()
    return {'ok': True, 'path': catalog.rel(target)}


def _handle_mcp_config() -> dict:
    import mcp_clients

    return mcp_clients.inspect_clients(BASE)


def _handle_install_dsh(d: dict) -> dict:
    import mcp_clients

    target = mcp_clients.install_dsh(BASE, profile=str(d.get('profile') or ''))
    return {'ok': True, 'path': str(target)}


def _handle_install_client(d: dict) -> dict:
    import mcp_clients

    client = str(d.get('client') or '').strip().lower()
    if client == 'dsh':
        target = mcp_clients.install_dsh(BASE, profile=str(d.get('profile') or ''))
    else:
        target = mcp_clients.install_json_client(client, BASE)
    return {'ok': True, 'path': str(target)}


def dispatch(action: str, d: dict):
    if action == 'materialNote':
        import documents
        import material_notes
        if 'body' not in d:
            with LOCK, catalog.connection() as c:
                path = documents.selected([d['path']])[0]
                return material_notes.lookup(c, [catalog.rel(path)])
        with LOCK, documents.exclusive(), catalog.connection() as c:
            documents.recover_moves(c)
            path = documents.selected([d['path']])[0]
            return material_notes.save(c, path, d['body'], d.get('previous',''))
    if action in ('chooseImport', 'pasteImport'):
        import documents
        import file_import
        paste = action == 'pasteImport'
        if paste:
            paths, move = file_import.clipboard()
        else:
            paths, move = file_import.choose(d.get('folder') is True), True
        if not paths:
            return {'empty': True}
        with IMPORT_LOCK, documents.exclusive():
            try:
                result = file_import.import_paths(paths, d['target'], move, paste=paste)
                return {**result, 'move': move}
            finally:
                snapshots.clear()
    if action == 'documents':
        import documents
        if d.get('op') == 'open':
            return documents.manage(d, _send_to_recycle_bin)
        with LOCK, IMPORT_LOCK, documents.exclusive():
            try:
                return documents.manage(d, _send_to_recycle_bin)
            finally:
                snapshots.clear()
    if action in ('diagnose', 'exportDiagnostics', 'backups', 'backupMode', 'backupNow', 'restoreCopy'):
        return maintenance_action(action, d)
    if action == 'resetSettings':
        return _handle_settings(bg.DEFAULT)
    if action == 'feedback':
        webbrowser.open(f'https://github.com/{UPDATE_REPO}/issues/new/choose')
        return {'ok': True}
    if action in ('correct', 'create', 'undo', 'assign'):
        import documents
        with LOCK, documents.exclusive():
            r = catalog.action(action, d)
            inventory(True)
            return r
    if action == 'home':
        return overview()
    if action == 'pulse':
        if d.get('brief'):
            return {'manual': manual.copy(), 'monitor': monitor(brief=True)}
        return {
            'signature': stamp(), 'update': update_snapshot(), 'visual': visual_stats(), 'monitor': monitor(),
            'indexed': count('knowledge.sqlite', 'stamp'),
            'chunks': count('knowledge.sqlite', 'origin') + count('knowledge.sqlite', 'branch'),
            'manual': manual.copy(), 'download': dl_snapshot(), 'files': len(inventory()),
        }
    if action == 'videoFrame':
        return _handle_video_frame(d)
    if action == 'transcript':
        return catalog.speech.read_media(path=d['path'], pack_repeats=False, word_times=bool(d.get('raw')), raw=bool(d.get('raw')), cursor=int(d.get('cursor', 0)), limit=60)
    if action == 'openShelf':
        p = catalog.safe(DOC / catalog.INBOX) if d['shelf'] == catalog.INBOX else catalog.shelf(d['shelf'])
        os.startfile(str(p))
        return {}
    if action == 'memoryWindow':
        lnk = BASE / '记忆与经验.lnk'
        if lnk.is_file():
            os.startfile(str(lnk))
        else:
            subprocess.Popen([bg._py(windowless=True), str(BASE / 'record_viewer.py')], cwd=BASE, creationflags=subprocess.CREATE_NO_WINDOW)
        return {}
    if action == 'model':
        return _handle_model(d)
    if action == 'setupProbe':
        import setup_probe
        return {'message': setup_probe.check(MODELS)}
    if action == 'modelCatalog':
        return model_catalog()
    if action == 'startDownload':
        return start_download(d.get('ids'), d.get('mirror', True))
    if action == 'cancelDownload':
        return cancel_download()
    if action == 'dismissSetup':
        atomic_write(BACKGROUND / 'setup-dismissed.txt', b'1')
        return {'ok': True}
    if action == 'theme':
        return _handle_theme(d)
    if action == 'machine':
        return machine()
    if action == 'quality':
        return _quality_report()
    if action == 'verify':
        import structure

        if not isinstance(d['body'], str) or not d['body'].strip():
            raise ValueError('请填写核对后的正文')
        with LOCK:
            return structure.review(source_path(d['id']), d['h'], int(d['page']), d['body'], int(d['version']))
    if action == 'image':
        return preview(d)
    if action == 'readingPage':
        return {'page': reading_page(d)}
    if action == 'info':
        return info(d)
    if action == 'monitor':
        if d['pause']:
            bg.FLAG.touch()
        else:
            bg.start()
        return monitor()
    if action == 'settings':
        return _handle_settings(d)
    if action == 'index':
        return _handle_index(d)
    if action == 'folder':
        destination = {'documents': DOC, 'reports': REPORTS, 'base': DATA,
                       'backups': BACKGROUND / 'backups'}[d['folder']]
        destination.mkdir(parents=True, exist_ok=True)
        os.startfile(str(destination))
        return {}
    if action == 'studio':
        import study_studio
        if d.get('op') in ('save','delete','course','recent'):
            with LOCK:
                return study_studio.dispatch(d)
        return study_studio.dispatch(d)
    if action == 'saveStyle':
        import library3

        with LOCK:
            return library3.save_style(d)
    if action == 'purgeRemoved':
        with LOCK:
            return purge_removed()
    if action == 'probeUrl':
        import media_fetch

        return media_fetch.probe_url(d.get('url', ''))
    if action == 'fetchStatus':
        return dict(fetch_state)
    if action == 'fetchUrl':
        return start_fetch(d)
    if action == 'checkUpdate':
        return schedule_update('check')
    if action == 'installUpdate':
        return schedule_update('install')
    if action == 'updateMode':
        return change_update_mode(d.get('mode'))
    if action == 'openRelease':
        url = str(d.get('url') or f'https://github.com/{UPDATE_REPO}/releases').strip()
        if url not in (updater.RELEASES, update_snapshot()['url']):
            raise ValueError('无效的更新链接')
        webbrowser.open(url)
        return {'ok': True}
    if action == 'mkdir':
        import documents
        with LOCK, documents.exclusive():
            return _handle_mkdir(d)
    if action == 'mcpConfig':
        return _handle_mcp_config()
    if action == 'installDsh':
        return _handle_install_dsh(d)
    if action == 'installClient':
        return _handle_install_client(d)
    raise ValueError('操作不存在')


def ingest(handler, name: str, size: int) -> dict:
    import source

    parts = urllib.parse.unquote(name).split('/')
    if len(parts) > 24 or any(not x.strip() or x != x.strip() or x.endswith('.') or _RE_BAD_SEG.search(x) or catalog.reserved(x) for x in parts):
        raise ValueError('请使用有效文件名')
    p = DOC.joinpath(*parts)
    catalog.safe(p)
    if len(parts) < 2 or parts[0] not in catalog.shelves() + [catalog.INBOX]:
        raise ValueError('请指定知识库或投递箱')
    if p.name.startswith('~$') or p.suffix.lower() not in source.allowed | catalog.MEDIA | catalog.speech.SIDE or not p.resolve().is_relative_to(DOC.resolve()):
        raise ValueError('仅支持资料文件')

    is_media = p.suffix.lower() in catalog.MEDIA
    if size <= 0 or (not is_media and size > 2**31):
        raise ValueError('文件为空或文档大于 2GB')
    digest = hashlib.sha256()
    media_info = None
    import documents
    with IMPORT_LOCK, documents.exclusive():
        catalog.safe(p)
        p.parent.mkdir(exist_ok=True, parents=True)
        if p.exists():
            raise ValueError('同名文件已存在，未覆盖')
        if size + 128 * 1024**2 > shutil.disk_usage(p.parent).free:
            raise ValueError('可用磁盘空间不足')
        tmp = p.with_name(f'.{secrets.token_hex(12)}.part')
        try:
            with tmp.open('xb') as fh:
                left = size
                while left:
                    chunk = handler.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        raise ValueError('上传中断')
                    fh.write(chunk)
                    digest.update(chunk)
                    left -= len(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            if is_media:
                media_info = catalog.media_v1.probe(tmp)
            if p.exists():
                raise ValueError('同名文件已存在，未覆盖')
            tmp.rename(p)
        finally:
            tmp.unlink(missing_ok=True)
        if parts[0] != catalog.INBOX:
            with catalog.connection() as c:
                catalog.record(c, catalog.rel(p), catalog.rel(p), digest.hexdigest(), '手动指定', '已导入指定课程', 'done')
                if is_media:
                    catalog.media_v1.register(c, p, digest.hexdigest(), media_info)
    return {'imported': p.name}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, fmt: str = 'application/json; charset=utf-8', code: int = 200) -> None:
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', fmt)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header('Content-Security-Policy', CSP_HEADER)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        name = 'index.html' if self.path == '/' else self.path[1:]
        if self.headers.get('Host') != self.server.host or name not in STATIC_FILES:
            self.send({}, code=404)
            return
        self.send((STATIC / name).read_bytes(), MIME_TYPES[name.rsplit('.', 1)[-1]])

    def do_POST(self) -> None:
        global LAST, BOOT
        if self.headers.get('Host') != self.server.host or self.headers.get('Origin') != f'http://{self.server.host}':
            self.send({'error': '非本机会话'}, code=403)
            return
        key = self.headers.get('X-Session', '')
        if self.path == '/session':
            with AUTH:
                if BOOT and key.isascii() and secrets.compare_digest(key, BOOT):
                    BOOT = None
                    self.send({'key': TOKEN})
                    return
        if not key.isascii() or not secrets.compare_digest(key, TOKEN):
            self.send({'error': '本地会话无效，请重新启动控制台'}, code=403)
            return
        LAST = time.monotonic()
        try:
            length = int(self.headers.get('Content-Length', 0))
            if update_snapshot()['stage'] == 'installing' and self.path != '/pulse':
                raise ValueError('正在安装新版，请稍后重试')
            if self.path == '/import':
                result = ingest(self, self.headers['X-File'], length)
            else:
                if not 0 <= length <= (8 * 1024 * 1024 if self.path == '/documents' else 150000):
                    raise ValueError('请求过大')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('请求无效')
                result = dispatch(self.path[1:], data)
            if isinstance(result, bytes):
                self.send(result, 'image/png' if self.path == '/videoFrame' else 'image/jpeg')
            else:
                self.send(result)
        except (ConnectionError, BrokenPipeError):
            pass
        except Exception as exc:
            self.send({'error': str(exc)[:280]}, code=400)


def _tint_window(dark: bool = False, wait: float = 0) -> bool:
    """Apply Windows 11 DWM caption & text colors to match LocalRAG light/dark canvas seamlessly."""
    try:
        import ctypes

        u32 = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        bg_color = 0x0015100D if dark else 0x00FCF6F2
        fg_color = 0x00F9F5F1 if dark else 0x0042290F
        im = ctypes.c_int(1 if dark else 0)
        c_bg = ctypes.c_int(bg_color)
        c_fg = ctypes.c_int(fg_color)
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        deadline = time.monotonic() + wait
        while True:
            found = []

            def cb(hwnd, _):
                if u32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(128)
                    u32.GetWindowTextW(hwnd, buf, 128)
                    if 'AnchorRAG' in buf.value or 'LocalRAG' in buf.value:
                        found.append(hwnd)
                return True

            u32.EnumWindows(WNDENUMPROC(cb), 0)
            for hwnd in found:
                dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(im), 4)
                dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(c_bg), 4)
                dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(c_fg), 4)
            if found or time.monotonic() >= deadline:
                return bool(found)
            time.sleep(0.15)
    except Exception:
        return False


def main() -> None:
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.host = f'127.0.0.1:{server.server_port}'
    url = f'http://{server.host}/#{BOOT}'
    if '--test' in sys.argv:
        print(url, flush=True)
    else:
        edge = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'
        if edge.is_file():
            subprocess.Popen([
                edge, f'--app={url}', f'--user-data-dir={BACKGROUND / "ConsoleProfile"}',
                '--no-first-run', '--disable-sync', '--disable-background-networking', '--window-size=1370,910',
            ])
            tf = BACKGROUND / 'theme.txt'
            init_dark = tf.is_file() and tf.read_text('utf-8').strip() == 'dark'
            threading.Thread(target=_tint_window, args=(init_dark, 6), daemon=True).start()
        else:
            webbrowser.open(url)
    server.timeout = 1
    next_backup = next_check = 0
    while time.monotonic() - LAST < 300 or _busy() or UPDATE_JOB.locked():
        if '--test' not in sys.argv and time.monotonic() >= next_check:
            schedule_update()
            next_check = time.monotonic() + 30
        if '--test' not in sys.argv and time.monotonic() >= next_backup:
            if not UPDATE_JOB.locked() and not _busy() and not sync_busy():
                next_backup = time.monotonic() + 3600
                if bg.get('backup-mode.json').get('weekly') is True:
                    threading.Thread(target=weekly_backup, daemon=False).start()
        server.handle_request()
    server.server_close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        (BACKGROUND / 'console-error.log').write_text(traceback.format_exc(), 'utf-8')
        raise
