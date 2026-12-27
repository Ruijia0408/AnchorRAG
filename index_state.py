"""Cross-process corpus invalidation. Writers include old clients and file moves."""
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


def changed(conn, sources, key, in_scope=None):
    if not table_exists(conn, 'stamp') or not table_exists(conn, 'source_page'):
        return True
    indexed = dict(conn.execute('''select path,h from stamp s where exists
        (select 1 from source_page p where p.path=s.path and p.h=s.h)'''))
    if in_scope is not None:
        indexed = {path: h for path, h in indexed.items() if in_scope(path)}
    if len(indexed) != len(sources):
        return True
    try:
        return any(indexed.get(str(p)) != key(p) for p in sources)
    except OSError:
        return True
