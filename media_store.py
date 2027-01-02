"""Media table definitions and progress queries. No inference dependencies."""
from __future__ import annotations

VERSION = 'v3.1-Qwen3.5-4B'


def audio_schema(c) -> None:
    c.execute('create table if not exists vad_span(job text,a integer,b integer,used_a integer,used_b integer,mode text,primary key(job,a,b))')
    c.execute('create table if not exists word_time(job text,a integer,b integer,sig text,state text,items text,primary key(job,a,b))')


def speech_schema(c) -> None:
    audio_schema(c)
    c.executescript("""
    create table if not exists speech_link(path text primary key,job text,h text,side text,detail text);
    create index if not exists speech_job_idx on speech_link(job);
    create table if not exists speech_job(job text primary key,duration integer,model text,source text,state text,warning text);
    create table if not exists speech_part(job text,a integer,b integer,src text,raw text,clean text,flag text,attempts text,primary key(job,a,b,src));
    """)


def video_schema(c) -> None:
    c.executescript("""
    create table if not exists video_job(id text primary key,h text,ms integer,scanned integer,state text,issue text);
    create table if not exists video_event(job text,t integer,frame text,reason text,primary key(job,t));
    create table if not exists video_fact(frame text,version text,body text,flag text,primary key(frame,version));
    create table if not exists video_pick(job text,t integer,primary key(job,t));
    create index if not exists video_cache on video_event(frame);
    """)


def key(h: str) -> str:
    return f'{VERSION}-s2-{h}'


def status(c, h: str) -> dict:
    row = c.execute("""
        select j.state,j.issue,j.scanned,j.ms,count(k.t),count(f.body),coalesce(sum(f.flag!=''),0),count(e.t)
        from video_job j
        left join video_event e on j.id=e.job
        left join video_pick k on k.job=e.job and k.t=e.t
        left join video_fact f on k.t is not null and e.frame=f.frame and f.version=?
        where j.id=? group by j.id
    """, (VERSION, key(h))).fetchone()
    if not row:
        return {'state': 'pending', 'frames': 0, 'read': 0}
    return dict(zip(('state', 'issue', 'scanned_ms', 'duration_ms', 'frames', 'read', 'risks', 'candidates'), row))


def summary(c, path: str) -> dict:
    row = c.execute("""
        select l.job,l.detail,j.source,j.duration,j.model,count(p.a),sum(p.flag!=''),max(p.b)
        from speech_link l join media_info i on i.path=l.path and i.h=l.h
        join speech_job j using(job) left join speech_part p using(job)
        where l.path=? group by l.job
    """, (path,)).fetchone()
    if not row:
        return {}
    return {
        'detail': row[1], 'origin': row[2], 'duration': row[3], 'model': row[4],
        'parts': row[5], 'risks': row[6] or 0, 'until': row[7] or 0,
    }
