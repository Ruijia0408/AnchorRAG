"""Local maintenance operations. No originals, logs or paths in exported diagnostics."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import time

from dbcore import APP_VERSION, read_json, write_json
from scripts.snapshot import DATABASES, PREFERENCES, transfer

BACKUP_ID = re.compile(r'(manual|weekly)-[0-9]{8}-[0-9]{6}-[0-9]{6}')
MIN_FREE = 512 * 1024**2


def backup_status(root):
    folder = root / 'Background/backups'
    entries = []
    for item in folder.glob('*'):
        if BACKUP_ID.fullmatch(item.name) and item.resolve() == item and (item / 'snapshot.json').is_file():
            entries.append({'id': item.name, 'time': int(item.stat().st_mtime),
                            'size': sum((item / n).stat().st_size for n in DATABASES + PREFERENCES
                                        if (item / n).is_file())})
    entries.sort(key=lambda x: x['time'], reverse=True)
    weekly = read_json(root / 'Background/backup-mode.json').get('weekly') is True
    full = sum(e['id'].startswith('weekly-') for e in entries) >= 3
    due = weekly and not full and (not entries or time.time() - entries[0]['time'] >= 7 * 86400)
    return dict(entries=entries, weekly=weekly, full=full, due=due,
                available=(root / DATABASES[0]).is_file(), free=shutil.disk_usage(root).free)


def snapshot(root, restore_id=None, weekly=False):
    folder = root / 'Background/backups'
    folder.mkdir(parents=True, exist_ok=True)
    if folder.resolve() != folder:
        raise ValueError('备份目录不能是链接')
    prefix = 'weekly' if weekly else 'manual'
    source = root
    if restore_id is not None:
        if not isinstance(restore_id, str) or not BACKUP_ID.fullmatch(restore_id):
            raise ValueError('请选择已有备份')
        prefix = 'restored'
        source = folder / restore_id
        if source.resolve() != source or not (source / 'snapshot.json').is_file():
            raise ValueError('找不到该备份')
    # An online database may have most new pages in its write-ahead log.
    inputs = DATABASES + PREFERENCES + tuple(n + '-wal' for n in DATABASES)
    size = sum((source / n).stat().st_size for n in inputs if (source / n).is_file())
    if shutil.disk_usage(folder).free < size + MIN_FREE:
        raise ValueError('可用空间不足，操作后须至少保留 512 MB')
    target = folder / (prefix + datetime.now().strftime('-%Y%m%d-%H%M%S-%f'))
    transfer(source, target, restore=restore_id is not None)
    return target.name


def diagnostics(root, models, visual):
    databases = {}
    for name in DATABASES:
        path = root / name
        if not path.is_file():
            databases[name] = '未创建'
            continue
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
                databases[name] = '正常' if conn.execute('pragma quick_check').fetchall() == [('ok',)] else '异常'
        except sqlite3.Error:
            databases[name] = '无法检查'
    return {
        'version': APP_VERSION, 'python': platform.python_version(), 'system': platform.system(),
        'created': datetime.now().isoformat(timespec='seconds'),
        'free': shutil.disk_usage(root).free, 'databases': databases,
        'models': {m['name']: bool(m['ok']) for m in models},
        'pages': {key: visual.get(key, 0) for key in ('total', 'done', 'failed', 'risk', 'awaiting_review')},
        'review_failed': visual.get('checks', {}).get('failed', 0),
    }


def export(root, report):
    name = datetime.now().strftime('diagnostics-%Y%m%d-%H%M%S-%f.json')
    write_json(root / 'Reports' / name, report)
    return name
