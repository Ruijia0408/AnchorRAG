"""Cross-process corpus invalidation. Writers include old clients and file moves."""
import os

from dbcore import table_exists


def install(conn):
    # Random generations also avoid collisions after restoring a previous snapshot.
    with conn:
        conn.execute('create table if not exists corpus_generation(id integer primary key, token blob)')
        conn.execute('insert or ignore into corpus_generation values(1,randomblob(16))')
        for table in ('vec', 'origin', 'branch', 'source_page'):
            for event in ('insert', 'update', 'delete'):
                conn.execute(f"""create trigger if not exists corpus_{table}_{event}
                    after {event} on {table} begin
                    update corpus_generation set token=randomblob(16) where id=1;
                    end""")


def generation(conn):
    if table_exists(conn, 'corpus_generation'):
        row = conn.execute('select token from corpus_generation where id=1').fetchone()
        if row:
            return row[0]
    return None


def _range(folder):
    """Use stamp's path index for the file itself and its descendants, never sibling prefixes."""
    path = str(folder)
    return ' where (path=? or (path>=? and path<?))', (path, path + os.sep, path + chr(ord(os.sep) + 1))


def changed(conn, sources, key, in_scope=None, *, folder=None):
    if not table_exists(conn, 'stamp') or not table_exists(conn, 'source_page'):
        return True
    where, params = _range(folder) if folder is not None else (' where 1', ())
    indexed = dict(conn.execute('select path,h from stamp s' + where + ''' and exists
        (select 1 from source_page p where p.path=s.path and p.h=s.h)''', params))
    if in_scope is not None:
        indexed = {path: h for path, h in indexed.items() if in_scope(path)}
    if len(indexed) != len(sources):
        return True
    try:
        return any(indexed.get(str(p)) != key(p) for p in sources)
    except OSError:
        return True


def scoped_updates(conn, folder, sources, key):
    """Under sync.lock, only accept additions/edits. None requires global move reconciliation."""
    where, params = _range(folder)
    indexed = {name: (h, warn, ready) for name, h, warn, ready in conn.execute(
        '''select path,h,warn,exists(select 1 from source_page p where p.path=s.path and p.h=s.h)
           from stamp s''' + where, params)}
    if indexed.keys() - {str(p) for p in sources}:
        return None
    pending, warnings = [], []
    for p in sources:
        name = str(p)
        try:
            h = key(p)
        except OSError:
            return None
        if name not in indexed:
            # A new name with existing content may be the destination of an external move.
            if conn.execute('select 1 from stamp where h=? limit 1', (h,)).fetchone():
                return None
        elif indexed[name][0] == h and indexed[name][2]:
            if indexed[name][1]:
                warnings.append(indexed[name][1])
            continue
        pending.append(p)
    return pending, warnings
