"""Cost and fidelity policy. Offline only. No model-specific invoice assumptions."""
from __future__ import annotations

import functools
import hashlib
import os
import re
import sys
from collections import Counter
from math import ceil
from pathlib import Path

from dbcore import DATA as ROOT, table_exists

here = ROOT

_VOCAB_SHA = '446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d'
_RE_CHAPTER = re.compile(r'第([一二三四五六七八])(?:章|专题)')
_RE_IMG_STAMP = re.compile(r'IMG_(\d{8})_(\d{6})')
_RE_WATCH_TOK = re.compile(r'\d+(?:\.\d+)?|不|非|无|未|禁止|必须|只有|不得|不可')
_RE_FRAG_SPLIT = re.compile(r'[。！？；\n]')
_RE_WS = re.compile(r'\s+')
_RE_NUMBER = re.compile(r'(?<![\d.])\d+(?:\.\d+)?(?:%|％|万|亿|千|百)?')
_RE_NEGATIVE = re.compile(r'不|未|非|无|没')


@functools.cache
def encoder():
    folder = here / 'benchmark'
    vocab = folder / 'cache/fb374d419588a4632f3f557e76b4b70aebbca790'
    if not vocab.exists() or hashlib.sha256(vocab.read_bytes()).hexdigest() != _VOCAB_SHA:
        return None
    sys.path.append(str(folder / 'deps'))
    import tiktoken

    os.environ['TIKTOKEN_CACHE_DIR'] = str(folder / 'cache')
    return tiktoken.get_encoding('o200k_base')


def units(text: str) -> int | None:
    try:
        enc = encoder()
        return len(enc.encode_ordinary(text)) if enc else None
    except Exception:
        return None


def course_key(path: Path) -> tuple:
    folder = path.parent.name
    m = _RE_CHAPTER.match(folder)
    if folder.startswith('绪论'):
        k = 0
    elif m:
        k = '绪一二三四五六七八'.index(m[1])
    else:
        k = 9
    stamp = _RE_IMG_STAMP.search(path.name)
    return k, (stamp[1] + stamp[2]) if stamp else 'Z', path.name


def is_course(path: Path) -> bool:
    return '思政ppt' in path.parts and path.suffix.lower() in ('.jpg', '.jpeg')


def risk(info: dict) -> list[str]:
    return ['有无法辨认的内容'] if '[不清]' in info['text'] else []


def watch(a: str, b: str) -> bool:
    return Counter(_RE_WATCH_TOK.findall(a)) != Counter(_RE_WATCH_TOK.findall(b))


def record(conn, job: str, content: str | None = None, image=None) -> None:
    conn.execute('create table if not exists volume(j text,t integer,patches integer)')
    tokens = units(content) if content is not None else 0
    patches = ceil(image.width / 32) * ceil(image.height / 32) if image else 0
    conn.execute('insert into volume values(?,?,?)', (job, tokens, patches))


def stats(conn, job: str) -> dict:
    if not table_exists(conn, 'volume'):
        return {}
    a, b, k = conn.execute(
        'select sum(t),sum(patches),count(*) from volume where j=?',
        (job,),
    ).fetchone()
    return {'text_o200k_est': a, 'raw_32px_patches': b, 'recorded_calls': k}


def assess(info: dict) -> dict | None:
    return {'extra_review': True} if info.get('bad') or info.get('error') else None


def discrepancies(rows, limit: int = 50, check=None) -> list[dict]:
    """Only flag parallel claims with a changed number or negation. No source gets rewritten."""
    found: list[dict] = []
    seen: dict[tuple[str, str], tuple[str, dict]] = {}
    used: set[tuple[str, str]] = set()

    for i, row in enumerate(rows):
        if check and i % 10 == 0:
            check()
        for line in _RE_FRAG_SPLIT.split(row['text']):
            frag = _RE_WS.sub('', line)
            if not 8 <= len(frag) <= 150:
                continue
            for kind, pattern, repl in (
                ('数字或年份', _RE_NUMBER, '#'),
                ('否定词', _RE_NEGATIVE, ''),
            ):
                stripped = pattern.sub(repl, frag)
                if len(stripped.replace('#', '')) < 8:
                    continue
                if kind == '数字或年份' and '#' not in stripped:
                    continue
                k = (kind, stripped)
                if k not in seen:
                    seen[k] = (frag, row)
                    continue
                old, ref = seen[k]
                if frag == old or k in used or (ref['file'], ref['page']) == (row['file'], row['page']):
                    continue
                found.append({
                    'type': kind,
                    'a': {'file': ref['file'], 'page': ref['page'], 'excerpt': old},
                    'b': {'file': row['file'], 'page': row['page'], 'excerpt': frag},
                })
                used.add(k)
                if len(found) >= limit:
                    return found
    return found
