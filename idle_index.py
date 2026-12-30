"""Per-user LocalRAG idle worker. No cloud calls. Settings apply to background runs only."""
from __future__ import annotations

import ctypes as ct
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

import psutil

from dbcore import BACKGROUND, DB_PATH, DOCS, ROOT, open_db, read_json, write_json

STATE = BACKGROUND
STATE.mkdir(exist_ok=True)
FLAG = STATE / 'paused'
CANCEL = STATE / 'exit'
SETTINGS = STATE / 'settings.json'
DEFAULT = {
    'idle_seconds': 180,
    'cpu_percent': 35,
    'gpu_percent': 20,
    'minimum_free_mb': 2048,
    'poll_seconds': 15,
    'stable_seconds': 20,
}


def write(name: str, value) -> None:
    write_json(STATE / name, value, indent=2)


def get(name: str) -> dict:
    return read_json(STATE / name, {})


def status(state: str, **kw) -> None:
    write('status.json', {'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'pid': os.getpid(), 'state': state, **kw})


class Progress:
    """One task clock for manual and idle workers. Repeated checkpoints aren't advances."""
    def __init__(self, target=None):
        self.target = target
        self.started = time.time()
        self.last = None
        self.next_write = 0
        self.pages = 0
        self.step = ''

    def stage(self, phase):
        self.pages, self.step = 0, ''
        self(phase)

    def __call__(self, phase, p=None, n=0, total=0, page=0):
        relative = str(p.relative_to(DOCS)) if p and p.is_relative_to(DOCS) else (p.name if p and p != ROOT else '')
        marker = (phase, relative, n, total, page, self.pages, self.step)
        if marker == self.last:
            return
        now = time.monotonic()
        if self.target is None and self.last and self.last[0] == phase and self.last[1] and now < self.next_write:
            return
        self.last = marker
        data = dict(phase=phase, file=relative, current=n, position=n, total=total, page=page,
                    pages=self.pages, step=self.step, started=self.started, updated=time.time())
        if self.target is not None:
            self.target.update(data)
        else:
            status('正在' + phase, **data)
            self.next_write = now + 1


def config() -> dict:
    if not SETTINGS.exists():
        write('settings.json', DEFAULT)
    raw = read_json(SETTINGS, DEFAULT)
    return {k: max(1, int(raw.get(k, v))) for k, v in DEFAULT.items()}


def idle() -> int:
    last = (ct.c_uint * 2)(8, 0)
    if not ct.windll.user32.GetLastInputInfo(ct.byref(last)):
        return -1
    return ((ct.windll.kernel32.GetTickCount() - last[1]) & 0xFFFFFFFF) // 1000


def ac() -> bool:
    power = (ct.c_ubyte * 12)()
    return bool(ct.windll.kernel32.GetSystemPowerStatus(ct.byref(power))) and power[0] == 1


def gpu() -> tuple[int, int]:
    try:
        smi = Path(os.environ['SystemRoot']) / 'System32/nvidia-smi.exe'
        out = subprocess.check_output(
            [str(smi), '--query-gpu=utilization.gpu,memory.free', '--format=csv,noheader,nounits'],
            timeout=6, creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL,
        )
        values = [[int(n.strip()) for n in line.split(b',')] for line in out.splitlines() if line.strip()]
        return max(v[0] for v in values), min(v[1] for v in values)
    except Exception:
        try:
            from asr_vulkan import windows_load
            return windows_load()
        except Exception:
            return 101, 0


def idle_resources(busy, free, minimum):
    """When no supported discrete adapter exists, protect system RAM instead."""
    if busy <= 100 and free >= minimum:
        return busy, free
    try:
        from align_dml import adapters
        cards = adapters()
        if cards and max(row[2] for row in cards) < 3500 * 2**20:
            available = psutil.virtual_memory().available // 2**20
            return (busy if busy <= 100 else 0), available
    except (ImportError, OSError, ValueError, AttributeError):
        pass
    return busy, free


def decision(cfg: dict, power: bool, seconds: int, cpu: float, g: int, free: int) -> str:
    if not power:
        return '等待接通电源'
    if seconds < cfg['idle_seconds']:
        return '等待电脑空闲'
    if cpu >= cfg['cpu_percent']:
        return '等待 CPU 负载降低'
    if g > 100:
        return 'GPU 状态不可用，稍后重试'
    if g >= cfg['gpu_percent'] or free < cfg['minimum_free_mb']:
        return '等待 GPU 负载降低'
    return ''


def worker_times():
    times = {}
    try:
        root = psutil.Process()
        for proc in [root, *root.children(recursive=True)]:
            try:
                t = proc.cpu_times()
                times[proc.pid] = t.user + t.system
            except psutil.Error:
                continue
    except psutil.Error:
        pass
    return times


def external_load(cpu, busy, before, after, elapsed, threshold):
    # Subtract only processes present across the sample. Never discount VRAM.
    used = sum(max(0, after[p] - before[p]) for p in before.keys() & after.keys())
    cpu = max(0, cpu - 100 * used / max(elapsed, .001) / (psutil.cpu_count() or 1))
    if threshold <= busy <= 100 and after:
        try:
            from asr_vulkan import windows_load
            busy, _ = windows_load({f'pid_{p}' for p in after})
        except Exception:
            pass  # Retain whole-machine load if attribution is unavailable.
    return cpu, busy


class Guard:
    def __init__(self):
        self.running = False
        self.vision = False
        self.cfg = config()
        self.next = 0.0
        self.g = 101
        self.free = 0
        self.c = 100.0
        self.progress = Progress()

    def checkpoint(self) -> None:
        if CANCEL.exists():
            raise InterruptedError('已停止')
        if FLAG.exists():
            raise InterruptedError('手动暂停')
        if not ac():
            raise InterruptedError('等待接通电源')
        if idle() < self.cfg['idle_seconds']:
            raise InterruptedError('等待电脑空闲')

    def between_pages(self) -> None:
        self.checkpoint()
        # Reuse the four-second load sample across short frames.
        time.sleep(0.2)
        self.checkpoint()

    def reason(self) -> str:
        if CANCEL.exists():
            return '已停止'
        if FLAG.exists():
            return '手动暂停'
        power, seconds = ac(), idle()
        if not power or seconds < self.cfg['idle_seconds']:
            return decision(self.cfg, power, seconds, 0, 0, 0)
        now = time.monotonic()
        if now >= self.next:
            before = worker_times() if self.running else {}
            start = time.monotonic()
            self.c = psutil.cpu_percent(0.3)
            elapsed = time.monotonic() - start
            after = worker_times() if self.running else {}
            self.g, self.free = idle_resources(*gpu(), self.cfg['minimum_free_mb'])
            if self.running:
                self.c, self.g = external_load(self.c, self.g, before, after, elapsed,
                                                self.cfg['gpu_percent'])
            self.next = now + 4
        return decision(self.cfg, ac(), idle(), self.c, self.g, self.free)

    def __call__(self, p: Path, n: int, total: int, page: int) -> None:
        why = self.reason()
        if why:
            raise InterruptedError(why)
        if page and time.time() - p.stat().st_mtime < self.cfg['stable_seconds']:
            raise InterruptedError('等待文件写入完成')
        if total or page:
            phase = getattr(self, 'phase', '提取视觉结构' if self.vision else '本地处理')
            self.progress(phase, p, n, total, page)


def manifest() -> list[tuple[str, int, int]]:
    from source import files

    return [(str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in files()]


def quality(db, gate) -> dict:
    import rounds
    import structure
    import usage3

    summary = []
    seen: set[str] = set()
    progress = getattr(gate, 'progress', None)
    total = db.execute('select count(*) from source_page').fetchone()[0] if progress else 0
    for index, (name, page, uid) in enumerate(db.execute('select path,page,uid from source_page order by path,page')):
        if index % 10 == 0:
            gate(ROOT, 0, 0, 0)
            if progress:
                progress('检查处理结果', Path(name), index + 1, total, page)
        if uid in seen:
            continue
        seen.add(uid)
        data = structure.evidence(db, uid)
        if not data:
            continue
        outline = db.execute('select state,reason from outline where uid=?', (uid,)).fetchone()
        if outline and (outline[0] == 'failed' or
                        (outline[0] == 'candidate' and (outline[1] or '').startswith(('分区转录', '平铺转录')))):
            check = rounds.audit(db, uid)
            detail = check['reason'] if check and check['state'] == 'risk' else outline[1]
            summary.append({'file': str(Path(name).relative_to(DOCS)), 'page': page,
                            'extra_review': True, 'reason': detail, 'priority': 'high'})
            continue
        check = rounds.audit(db, uid)
        qa = {'extra_review': True, 'reason': check['reason']} if check and check['state'] in ('risk', 'failed') else usage3.assess(data)
        if qa and qa['extra_review']:
            summary.append({'file': str(Path(name).relative_to(DOCS)), 'page': page, **qa})

    if progress:
        progress.stage('核对跨页差异')
    evidence = (
        {'file': str(Path(name).relative_to(DOCS)), 'page': page, 'text': body}
        for name, page, body in db.execute(
            'select path,page,body from ('
            'select path,page,body from origin join vec using(id) union all '
            'select path,page,body from source_page join branch using(uid) join vec using(id)'
            ') order by path,page'
        )
    )
    hints = usage3.discrepancies(evidence, limit=200, check=lambda: gate(ROOT, 0, 0, 0))
    summary.sort(key=lambda r: r.get('priority') != 'high')
    return {'review': summary, 'possible_conflicts': hints, 'limit': 200, 'as_of': time.strftime('%Y-%m-%d %H:%M:%S')}


def single() -> int:
    g = Guard()
    why = g.reason()
    if why:
        status(why)
        return 2
    import rag
    import structure

    if not DOCS.is_dir():
        raise RuntimeError('Documents 目录不可用')
    g.progress.stage('检查资料清单')
    snapshot = manifest()
    before = fingerprint()
    with open_db(DB_PATH, timeout=20.0) as db:
        try:
            g.running = True
            warnings = rag.sync(db, gate=g, vision=True, retry=False)
            g(ROOT, 0, 0, 0)
            g.progress.stage('检查处理结果')
            checked = quality(db, g)
            if manifest() != snapshot or before != fingerprint():
                raise InterruptedError('资料变化，等待下一次扫描')
            count = db.execute('select count(*) from stamp').fetchone()[0]
            chunks = db.execute('select (select count(*) from origin)+(select count(*) from branch)').fetchone()[0]
            write('warnings.json', {'warnings': warnings})
            write('quality.json', checked)
            report = {
                'schema': 9, 'visual': structure.stats(db),
                'review': len(checked['review']), 'possible_conflicts': len(checked['possible_conflicts']),
                'files': count, 'found': len(snapshot), 'chunks': chunks,
                'warnings': len(warnings), 'finished': time.strftime('%Y-%m-%d %H:%M:%S'),
            }
            sig = fingerprint()
            if sig == before and count == len(snapshot) and manifest() == snapshot:
                write('complete.json', {'fingerprint': sig, **report})
            status('本轮完成', **report)
            return 0 if count == len(snapshot) else 3
        except InterruptedError as exc:
            status(str(exc))
            return 2
        except Exception as exc:
            status('预处理失败，稍后重试', error=str(exc)[:200])
            raise


def fingerprint(*, legacy=False) -> str:
    from source import change_time
    if not DOCS.is_dir():
        raise RuntimeError('资料目录不可用')
    docs_resolved = DOCS.resolve()
    h = hashlib.sha256()
    for p in sorted(DOCS.rglob('*')):
        if p.is_file() and not p.name.startswith('~$') and p.resolve().is_relative_to(docs_resolved):
            st = p.stat()
            fields = (str(p), st.st_mtime_ns, st.st_size)
            if not legacy:
                fields += (st.st_dev, st.st_ino, change_time(p, st))
            h.update(repr(fields).encode())
    return h.hexdigest()


def _py(windowless: bool = False) -> str:
    exe = Path(sys.executable)
    if windowless and exe.name.lower() == 'python.exe':
        pw = exe.with_name('pythonw.exe')
        if pw.is_file():
            return str(pw)
    return str(exe)


def watch() -> int:
    lock = (STATE / 'watch.lock').open('a+b')
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return 0
    CANCEL.unlink(missing_ok=True)
    write('monitor.json', {'pid': os.getpid(), 'started': time.strftime('%Y-%m-%d %H:%M:%S')})
    retry = 0.0
    prev = ''
    stable = 0.0
    while not CANCEL.exists():
        delay = 15
        try:
            g = Guard()
            delay = max(5, g.cfg['poll_seconds'])
            why = g.reason()
            if why:
                status(why, idle=idle())
            elif retry > time.time():
                status('上一轮报错，等待重试')
            else:
                comp = get('complete.json')
                # Retain a valid previous checkpoint until the next normal indexing pass.
                sig = fingerprint(legacy=comp.get('schema') == 8)
                if comp.get('schema') in (8, 9) and sig == comp.get('fingerprint') and DB_PATH.exists():
                    try:
                        import auto_tune
                        auto_tune.idle_step(g.checkpoint, _py(), status)
                    except InterruptedError:
                        status('等待电脑空闲')
                    except Exception as exc:
                        status('索引已同步', calibration=type(exc).__name__)
                    else:
                        status('索引已同步')
                    delay = max(45, delay)
                elif sig != prev:
                    prev = sig
                    stable = time.time()
                    status('检查文件是否写入完成')
                elif time.time() - stable >= g.cfg['stable_seconds']:
                    status('准备本地索引')
                    with (STATE / 'worker.log').open('ab') as log:
                        result = subprocess.run(
                            [_py(), '-X', 'utf8', str(ROOT / 'idle_index.py'), '--pass'],
                            cwd=ROOT, stdout=log, stderr=log,
                            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
                        )
                    if result.returncode not in (0, 2):
                        retry = time.time() + 300
        except Exception:
            write('error.json', {'error': traceback.format_exc()[-1100:]})
            status('环境异常，等待重试')
        for _ in range(delay):
            if CANCEL.exists():
                break
            time.sleep(1)
    status('已停止')
    return 0


def show() -> None:
    pid = get('monitor.json').get('pid', 0)
    running = pid and psutil.pid_exists(pid) and psutil.Process(pid).name().lower() in ('pythonw.exe', 'python.exe')
    print('后台监视器', '运行中' if running else '已停止')
    print('最近状态', get('status.json'))
    print('最近完整同步', get('complete.json'))
    if DB_PATH.exists():
        import structure

        with open_db(DB_PATH, readonly=True) as db:
            print('已索引文件数', db.execute('select count(*) from stamp').fetchone()[0])
            print('视觉结构', structure.stats(db))
    print('已暂停' if FLAG.exists() else '自动模式已启用')
    print('失败与警告', get('warnings.json').get('warnings', [])[:10])


def start() -> None:
    FLAG.unlink(missing_ok=True)
    subprocess.Popen(
        [_py(windowless=True), str(ROOT / 'idle_index.py'), '--watch'],
        cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True,
    )


if __name__ == '__main__':
    arg = sys.argv[-1]
    if arg == '--watch':
        sys.exit(watch())
    if arg == '--pass':
        sys.exit(single())
    if arg == '--pause':
        FLAG.touch()
    elif arg == '--resume':
        start()
    elif arg == '--stop':
        CANCEL.touch()
    elif arg == '--status':
        show()
    elif arg == '--check':
        g = Guard()
        print(g.reason(), idle(), ac(), psutil.cpu_percent(0.3), gpu())
    else:
        raise SystemExit('invalid argument')
