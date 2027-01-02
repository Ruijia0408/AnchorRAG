"""Windows record storage, per-kind connections and row decoding."""
from contextlib import contextmanager
import json
import sqlite3

import win32crypt


KINDS = {
    'memory': ('Memory', ['学习情况', '个人偏好', '长期目标', '技术环境', '其他']),
    'experience': ('Experience', ['编程经验', '项目记录', '问题解决', '错误复盘', '其他']),
}


def seal(data: bytes) -> bytes:
    return win32crypt.CryptProtectData(data, 'LocalRAG private v1', None, None, None, 1)


def reveal(data: bytes) -> bytes:
    try:
        return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]
    except Exception as exc:
        raise ValueError('记录解密失败。请使用原 Windows 账户，勿覆盖数据库。') from exc


@contextmanager
def connection(root, kind: str, write: bool = False):
    if kind not in KINDS:
        raise ValueError('选择 memory 或 experience')
    folder = root / KINDS[kind][0]
    folder.mkdir(exist_ok=True)
    p = folder / 'records.sqlite'
    if folder.is_symlink() or folder.is_junction() or p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):
        raise ValueError('记录库不能重定向')
    conn = sqlite3.connect(p, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('pragma secure_delete=on')
        conn.execute('pragma temp_store=memory')
        conn.execute('create table if not exists records(id text primary key, version integer, created text, modified text, payload blob, embedding blob)')
        if write:
            conn.execute('begin immediate')
        with conn:
            yield conn
    finally:
        conn.close()


def decode(row) -> dict:
    data = json.loads(reveal(row['payload']))
    return {**data, 'id': row['id'], 'version': row['version'], 'created': row['created'], 'modified': row['modified']}


def row_for(c, record_id: str):
    r = c.execute('select * from records where id=?', (record_id,)).fetchone()
    if r is None:
        raise ValueError('未找到记录，可能已经删除')
    return r
