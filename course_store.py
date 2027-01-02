"""Task schema, queries, progress, and eligibility of prior reviews."""
from __future__ import annotations

import collections
from contextlib import contextmanager
import json
import sqlite3

from dbcore import connect, table_exists
import catalog
import course5
import structure
import usage3


@contextmanager
def db(path):
    conn = connect(path, timeout=90.0, row_factory=sqlite3.Row)
    try:
        if not table_exists(conn, 'source_page'):
            structure.schema(conn)
        if not table_exists(conn, 'video_pick'):
            catalog.schema(conn)
        conn.executescript("""
        create table if not exists fresh_job(j text primary key);
        create table if not exists reuse_origin(j text,n int,source_job text,source_unit int,primary key(j,n));
        create table if not exists summary_depth(j text,n integer,tier text,primary key(j,n));
        create table if not exists job(id text primary key,goal text,mode text,scope text,created int);
        create table if not exists unit(j text,n int,name text,h text,page int,uid text,ph text,route text,why text,review int,alias int,seen int default 0,picture int default 0,card text,checked int default 0,reuse int default 0,primary key(j,n));
        create index if not exists ix_page on unit(uid,checked);
        create index if not exists ix_review_source on unit(name,h) where reuse=0 and card is not null;
        create table if not exists meter(j text,chars int,images int,px int);
        create table if not exists chapter(j text,first int,last int,title text,body text,primary key(j,first));
        create table if not exists history(j text,n int,ts int,card text);
        """)
        course5.schema(conn)
        with conn:
            yield conn
    finally:
        conn.close()


def manifest(c, j: str):
    job = c.execute('select * from job where id=?', (j,)).fetchone()
    if not job:
        raise ValueError('无此任务')
    return job


def get_unit(c, j: str, n: int):
    r = c.execute('select * from unit where j=? and n=?', (j, n)).fetchone()
    if not r:
        raise ValueError('单元不存在')
    return r


def stale_reuse(c, job):
    """A revised or reopened source review must not silently certify its copies."""
    return [r[0] for r in c.execute("""
        select u.n from reuse_origin o join unit u on u.j=o.j and u.n=o.n
        left join unit src on src.j=o.source_job and src.n=o.source_unit
        where u.j=? and u.reuse=1 and (src.checked is not 1 or src.card is not u.card
              or src.uid is not u.uid or src.h is not u.h or src.name is not u.name or src.page is not u.page)
        order by u.n""", (job,))]


def full_status(job: str, *, db) -> dict:
    with db() as c:
        m = manifest(c, job)
        data: dict = {'job': job, 'goal': m['goal'], 'mode': m['mode']}
        rows = c.execute(
            'select n,uid,route,alias,seen,picture,card is not null written,review,checked,reuse,'
            ' length(trim(json_extract(card,\'$.doubts\')))>0 uncertain from unit where j=? order by n',
            (job,),
        ).fetchall()
        data.update(
            total=len(rows),
            duplicates=sum(bool(r['alias']) for r in rows),
            reused=sum(r['reuse'] for r in rows),
            routes=dict(collections.Counter(r['route'] or 'pending' for r in rows)),
        )
        for k, test in (
            ('prepare', lambda r: not r['uid']),
            ('analysis', lambda r: r['uid'] and not r['alias'] and not r['written']),
            ('review', lambda r: r['written'] and r['review'] and not r['checked']),
        ):
            ns = [r['n'] for r in rows if test(r)]
            data[k] = {'pending': len(ns), 'next': ns[:8]}
        # A reviewed card may still contain explicitly unresolved questions.
        uncertain = [r['n'] for r in rows if r['uncertain'] and not r['alias']]
        data['unresolved'] = dict(count=len(uncertain), units=uncertain[:8])
        data['input'] = dict(
            c.execute(
                'select coalesce(sum(chars),0) characters,coalesce(sum(images),0) images,coalesce(sum(px),0) pixels from meter where j=?',
                (job,),
            ).fetchone()
        )
        data['input'].update(usage3.stats(c, job))
        data['media'] = course5.coverage(c, job)
        prior = c.execute('select signature from course_final where j=?', (job,)).fetchone()
        stale = stale_reuse(c, job)
        if stale:
            data.update(stale_reuse=stale, action='来源卡片已更新，请对这些单元 revisit 重新核验')
        data['brief_available'] = bool(not stale and prior and prior[0] == course5.signature(c, job))
        if data['brief_available']:
            try:
                course5.validate(c, m)
            except (ValueError, OSError):
                data.update(brief_available=False, source_changed=True)
        return data


ReviewedPage = collections.namedtuple('ReviewedPage', 'row strict same_scope image_checked')


def reviewed_pages(c, scope_rows, job=''):
    """Only original evidence can certify a review. Never promote a copied card."""
    sources, result, seen = {}, {}, set()
    for name, h in {(v[0], v[1]) for v in scope_rows}:
        for r in c.execute("""
            select u.*, f.signature, coalesce(d.tier,t.mode) as depth
            from unit u join job t on t.id=u.j
            left join summary_depth d on d.j=u.j and d.n=u.n
            left join course_final f on f.j=u.j
            where u.name=? and u.h=? and u.j<>? and u.reuse=0 and u.card is not null
                  and u.alias is null and u.route in ('image','text')
            order by u.rowid desc""", (name,h,job)):
            k = (name,h,r['page'])
            if k in seen:
                continue
            seen.add(k)
            if not r['checked'] or not r['uid']:
                continue
            card = json.loads(r['card'])
            if card.get('doubts') or not card.get('note'):
                continue
            if r['j'] not in sources:
                valid = bool(r['signature'] and r['signature'] == course5.signature(c,r['j']))
                same = valid and scope_rows == [tuple(v) for v in c.execute(
                    'select name,h,page from unit where j=? order by n', (r['j'],))]
                sources[r['j']] = valid, same
            valid, same = sources[r['j']]
            strict = valid and r['depth']=='strict' and r['review']
            # A balanced image review is sufficient for balanced work only.
            image_checked = valid and r['route']=='image' and r['review']
            if card.get('portable') is True or (same and (strict or image_checked)):
                result[k] = ReviewedPage(r, bool(strict), same, bool(image_checked))
    return result


def _use_review(c, row, old, obj):
    updated = c.execute("""update unit set uid=?,ph=?,route=?,why=?,review=?,card=?,checked=1,reuse=1
                           where j=? and n=? and uid is null""",
                        (obj['uid'], obj['ph'], old['route'], '复用已核知识卡；' + (old['why'] or ''),
                         old['review'], old['card'], row['j'], row['n']))
    if updated.rowcount:
        c.execute('insert or replace into reuse_origin values(?,?,?,?)',
                  (row['j'],row['n'],old['j'],old['n']))
    c.commit()


def plan_schema(c):
    c.execute('''create table if not exists summary_point(
        id text,n integer,point text,primary key(id,n,point))''')
    c.execute('''create table if not exists summary_topic(
        id text,n integer,file text,title text,explicit integer,primary key(id,n))''')
    c.execute('''create table if not exists summary_equation(
        id text, n integer, family text, value text, primary key(id,n,family,value))''')
    c.execute('create table if not exists summary_plan(id text primary key, data text)')
    c.execute('''create table if not exists summary_read(
        id text, n integer, pending integer, risk integer, badge integer, primary key(id,n))''')


def load_plan(db, plan_id):
    with db() as c:
        plan_schema(c)
        row = c.execute('select data from summary_plan where id=?', (plan_id,)).fetchone()
    if not row:
        raise ValueError('未知计划，请先 summary_plan')
    return json.loads(row[0])
