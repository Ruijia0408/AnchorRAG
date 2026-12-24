"""Per-job study practice, kept separate from evidence verification."""
import time


def practice(job: str, unit: int = 0, outcome: str = '', mistake: str = '', limit: int = 10) -> dict:
    """查看指定任务的练习进度与到期错题。仅在用户明确要求记录时提交 unit 和 outcome (wrong 或 right)，mistake 可写错因。"""
    import library3 as lib

    with lib.db() as db:
        lib.manifest(db, job)
        db.execute("""create table if not exists practice_history(
            j text, n integer, at integer, correct integer, mistake text, streak integer, due integer)""")
        db.execute('create index if not exists ix_practice on practice_history(j,n)')
        now = int(time.time())
        if unit or outcome or mistake:
            if outcome not in ('right','wrong') or unit < 1 or len(mistake) > 1000:
                raise ValueError('请指定有效单元和 right 或 wrong，错因限 1000 字。')
            db.execute('begin immediate')
            r = lib.get_unit(db, job, unit)
            if not r['card'] or r['alias']:
                raise ValueError('请使用已建卡的原始单元')
            lib.source_path(r)
            last = db.execute('select streak from practice_history where j=? and n=? order by rowid desc limit 1',
                              (job,unit)).fetchone()
            right = outcome == 'right'
            streak = ((last[0] if last else 0) + 1) if right else 0
            delay = (0,1,3,7,14,30)[min(streak,5)]
            db.execute('insert into practice_history values(?,?,?,?,?,?,?)',
                       (job,unit,now,right,mistake.strip(),streak,now+delay*86400))
        rows = db.execute("""select u.n,u.name,u.page,p.due,p.correct,p.mistake from unit u
            left join practice_history p on p.rowid=(select max(rowid) from practice_history
            where j=u.j and n=u.n) where u.j=? and u.card is not null and u.alias is null
            order by coalesce(p.correct,2),p.due,u.n""",(job,)).fetchall()
        due = [r for r in rows if r['due'] is not None and r['due'] <= now]
        return dict(total=len(rows), practiced=sum(r['due'] is not None for r in rows),
                    wrong=sum(r['correct']==0 for r in rows), due=len(due),
                    review=[dict(r) for r in due[:max(1,min(limit,50))]])
