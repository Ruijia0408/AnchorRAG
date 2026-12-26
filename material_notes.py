"""User-authored material handling notes. Never derive these from indexed content."""
from pathlib import Path

import catalog
from dbcore import table_exists


PREVIEW_LENGTH = 32


def previews(c):
    """Only short labels go to the console. Fetch full text on demand."""
    if not table_exists(c, 'material_note'):
        return {}
    return dict(c.execute('select path,substr(body,1,?) from material_note', (PREVIEW_LENGTH,)))


def lookup(c, paths):
    """Batch exact primary-key reads, with parent instructions before overrides."""
    if not table_exists(c, 'material_note'):
        return {}
    return _lookup(c, paths)


def _lookup(c, paths):
    keys = {}
    for path in paths:
        if not isinstance(path, str) or not path:
            continue
        key = Path(path)
        if key.is_absolute():
            if not key.is_relative_to(catalog.docs):
                continue
            key = key.relative_to(catalog.docs)
        if '..' in key.parts:
            continue
        for part in (*reversed(key.parents), key):
            if part.parts:
                keys[part.as_posix()] = len(part.parts)
    ordered = sorted(keys, key=keys.get)
    found = {}
    for start in range(0, len(ordered), 500):
        batch = ordered[start:start+500]
        params = ','.join('?' for _ in batch)
        found.update(c.execute(f'select path,body from material_note where path in ({params})', batch))
    return {name: found[name] for name in ordered if name in found}


def save(c, path, body, previous):
    if not isinstance(body, str) or len(body) > 2000:
        raise ValueError('备注最多 2000 字')
    c.execute('create table if not exists material_note(path text primary key, body text not null)')
    c.execute('begin immediate')
    name = catalog.rel(path)
    row = c.execute('select body from material_note where path=?', (name,)).fetchone()
    if (row[0] if row else '') != previous:
        raise ValueError('备注已在其他窗口修改，请重新打开')
    body = body.strip()
    if body:
        c.execute('insert or replace into material_note values(?,?)', (name, body))
    else:
        c.execute('delete from material_note where path=?', (name,))
    return {'path': name, 'preview': body[:PREVIEW_LENGTH]}


def relocate(c, pairs, copy=False):
    if not table_exists(c, 'material_note'):
        return
    for src, dst in pairs:
        name = catalog.rel(src)
        # SQLite's binary order places every descendant between '/' and '0'.
        # This uses the primary key even for paths containing '%' or '_'.
        args = (name, name+'/', name+'0')
        where = 'path=? or (path>=? and path<?)'
        if dst is not None:
            c.execute('insert or replace into material_note select ? || substr(path,?),body '
                      'from material_note where '+where, (catalog.rel(dst),len(name)+1,*args))
        if not copy:
            c.execute('delete from material_note where '+where, args)


def sources(tool, args, data):
    """Use the returned evidence, including aliases, not every file in the job."""
    for key in ('scope', 'file', 'path', 'target'):
        yield args.get(key)
    if tool in ('library', 'read_media', 'read_pages'):
        for row in data.get('files', []):
            yield row if isinstance(row, str) else row[0]
    if tool == 'library' and not args.get('scope'):
        for row in data.get('courses', []):
            yield row['scope']
    for field in ('hits', 'structures', 'knowledge', 'pages', 'units', 'review_pages',
                  'other_phrase_locations', 'pending_local'):
        rows = data.get(field)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    yield row.get('file')
                    for alias in row.get('same_text_sources', []):
                        yield alias.get('file')
    if tool == 'practice':
        for row in data.get('review', []):
            yield row.get('name')


def for_read(tool, args, result):
    import dbcore
    if not catalog.DB.is_file():
        return {}
    data = result if isinstance(result, dict) else {}
    with dbcore.open_db(catalog.DB, readonly=True) as c:
        if not table_exists(c, 'material_note'):
            return {}
        paths = list(sources(tool, args, data))
        job = args.get('job') or data.get('job')
        if isinstance(job, str) and job and table_exists(c, 'unit'):
            if args.get('unit'):
                paths.extend(r[0] for r in c.execute(
                    'select name from unit where j=? and n=?', (job, args['unit'])))
            elif tool in ('full_start', 'full_report') or (
                    tool == 'full_read' and args.get('stage') in ('brief', 'connections')):
                paths.extend(r[0] for r in c.execute('select distinct name from unit where j=?', (job,)))
            elif tool in ('full_status', 'practice', 'full_read') and table_exists(c, 'job'):
                paths.extend(r[0] for r in c.execute('select scope from job where id=?', (job,)))
        return _lookup(c, paths)
