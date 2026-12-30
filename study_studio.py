"""Local planning and output profiles for the desktop study studio."""
import json
import re
import statistics
from pathlib import Path

import adaptive_summary
import catalog
import pages3
import source

MODES = {'自动判断':'auto', '轻量直读':'lite', '深度全量':'balanced', '严格全图':'strict'}


def profiles():
    path = source.root / 'Background/study_profiles.json'
    return json.loads(path.read_text('utf8')) if path.exists() else dict(schemes={}, bindings={})


def bound_style(target, default):
    course = Path(target).parts[0] if Path(target).parts else ''
    state = profiles()
    saved = state.get('courses', {}).get(course)
    if saved is None:
        saved = state['schemes'].get(state['bindings'].get(course), {})
    return {**default, **saved}


def preferences(d):
    import library3 as lib
    state = profiles()
    course = d['course']
    if course not in catalog.shelves():
        raise ValueError('请选择有效知识库')
    if d['op'] == 'course':
        courses = state.setdefault('courses', {})
        if d.get('clear'):
            courses.pop(course, None)
            state['bindings'].pop(course, None)
        else:
            clean = lib.clean_style(d['style'])
            if clean['mode'] not in MODES:
                raise ValueError('无效模式')
            courses[course] = clean
    value = str(d.get('custom') or '').strip()[:3000]
    if value:
        history = state.setdefault('recent', {})
        history[course] = [value] + [v for v in history.get(course, []) if v != value][:7]
    source.atomic(source.root / 'Background/study_profiles.json',
                  json.dumps(state, ensure_ascii=False).encode())
    return state


def update_profile(d):
    import library3 as lib
    state = profiles()
    schemes, bindings = state['schemes'], state['bindings']
    name = d['name'].strip()
    if not name or len(name) > 60 or name in ('__proto__', 'constructor', 'prototype'):
        raise ValueError('请输入有效方案名，最多 60 字')
    if d['op'] == 'delete':
        schemes.pop(name, None)
        state['bindings'] = {k:v for k,v in bindings.items() if v != name}
    else:
        clean = lib.clean_style(d['style'])
        if clean['mode'] not in MODES:
            raise ValueError('无效模式')
        schemes[name] = clean
        course = d['course']
        if d.get('bind'):
            if course not in catalog.shelves():
                raise ValueError('请选择有效知识库')
            bindings[course] = name
        elif bindings.get(course) == name:
            bindings.pop(course)
    source.atomic(source.root / 'Background/study_profiles.json',
                  json.dumps(state, ensure_ascii=False).encode())
    return state


def inventory(course):
    import course5
    if course not in catalog.shelves():
        raise ValueError('请选择知识库')
    paths = source.files(source.docs / course) + course5.files(course)
    return [dict(path=catalog.rel(p), media=p.suffix.lower() in catalog.MEDIA, image=p.suffix.lower() in pages3.images)
            for p in sorted(paths, key=source.natural)]


def resolve(rel):
    p = catalog.safe(source.docs / rel)
    if not p.is_file() or catalog.course(p) not in catalog.shelves():
        raise ValueError('文件不存在或不可用')
    if p.suffix.lower() not in catalog.MEDIA and p not in source.files(p):
        raise ValueError('文件格式不受支持')
    return p


def ranges(spec, total, chapters):
    spec = spec.strip().replace('，', ',')
    if spec in ('', '全部内容', '全部', '仅重点与例题'):
        return [[1,total]]
    if chapters:
        top = min(c['level'] for c in chapters)
        chapters = [c for c in chapters if c['level']==top]
    if spec == '前一半章节':
        if not chapters:
            raise ValueError('没有可用章节，请指定页码')
        return [[1, chapters[(len(chapters)-1)//2]['last']]]
    match = re.fullmatch(r'第\s*(\d+)\s*(?:[-至]\s*(\d+))?\s*章', spec)
    if match:
        a,b = int(match[1]),int(match[2] or match[1])
        if not 1 <= a <= b <= len(chapters):
            raise ValueError('目录没有对应章节，请核对目录顺序或指定页码')
        return [[chapters[a-1]['first'],chapters[b-1]['last']]]
    out = []
    for part in spec.split(','):
        m = re.fullmatch(r'\s*(?:PDF\s*)?(?:p\.?|第)?\s*(\d+)(?:\s*[-~至—–]\s*(\d+))?\s*页?\s*', part, re.I)
        if not m:
            raise ValueError('请输入页码，例如 2-4,7；自然语言请用「定位内容」')
        a,b = int(m[1]),int(m[2] or m[1])
        if not 1 <= a <= b <= total:
            raise ValueError(f'页码超出 1–{total} 或起止顺序错误')
        out.append([a,b])
    merged = []
    for a,b in sorted(out):
        if merged and a <= merged[-1][1]+1:
            merged[-1][1] = max(merged[-1][1],b)
        else:
            merged.append([a,b])
    return merged


def texts(p):
    if not pages3.visual(p):
        return pages3.split_text(p), []
    with pages3.index_document(p) as doc:
        if doc is None:
            return [''], []
        return [page.get_text(sort=True) for page in doc], doc.get_toc()


_SLIDE = re.compile(r'^(?:幻灯片|slide)\s*\d+\s*[:：]?\s*', re.I)
_SECTION = re.compile(r'^(\d+(?:\.\d+)+)\.?\s*(?=[A-Za-z\u3400-\u9fff])')


def chapters(lines, toc):
    # Presentation software frequently creates one bookmark per slide.
    slides = bool(toc and sum(bool(_SLIDE.match(t)) for _,t,_ in toc)*2>=len(toc))
    headings = [(n,title,level) for level,title,n in toc if 1 <= n <= len(lines)] if not slides else []
    if not headings:
        bookmarks = {n:_SLIDE.sub('',title) for _,title,n in toc}
        for i,text in enumerate(lines,1):
            candidates = [bookmarks.get(i,''), *text.splitlines()[:5]]
            for line in candidates:
                title = line.strip().lstrip('➢✓❑ ')
                if not title or len(title)>85:
                    continue
                numbered = _SECTION.match(title)
                if numbered:
                    level = len(numbered[1].split('.'))
                elif adaptive_summary.heading(title):
                    level = len(title)-len(title.lstrip('#')) or 1
                else:
                    continue
                if not headings or headings[-1][1] != title:
                    headings.append((i,title,level))
                break
    out = []
    active = []
    for n,title,level in headings:
        while active and active[-1]['level']>=level:
            parent = active.pop()
            parent['last'] = max(parent['first'],n-1)
        entry = dict(first=n,last=len(lines),title=title[:100],level=level)
        active.append(entry)
        out.append(entry)
    return out


def locate(query, lines):
    terms = [t for t in re.split(r'只整理|帮我|我想|总结|关于|及相关|以及|和|与|的|[，,、\s]+',query)
             if len(t)>1 and t not in ('例题','相关例题','习题','相关内容','内容')]
    patterns=[x.casefold() for x in terms or [query.strip()]]
    hits=set()
    for i,text in enumerate(lines,1):
        normalized=''.join(text.split()).casefold()
        if any(term in normalized for term in patterns):
            hits.add(i)
    if re.search('例题|习题',query):
        hits.update(i+1 for i in list(hits) if i < len(lines) and re.search('例题|习题|Exercise',lines[i],re.I))
    return sorted(hits)


def topic(d):
    """Only return candidates. The caller explicitly selects intervals for planning."""
    import library3 as lib
    import speech
    query=d.get('query','').strip()
    if not query or len(query)>200 or not 1<=len(d['paths'])<=16:
        raise ValueError('请填写主题并分批选择资料')
    output=[]
    for path in d['paths']:
        result=dict(path=path, hits=[])
        output.append(result)
        try:
            p=resolve(path)
            if p.suffix.lower() in catalog.MEDIA:
                cursor=0
                while cursor is not None:
                    data=speech.read_media(path,cursor=cursor,raw=True,visual=False,limit=150)
                    if data.get('warning') or not data.get('segments'):
                        result['warning']=data.get('warning') or '暂无可用转写'
                    segments=data.get('segments',[])
                    for i in locate(query,[v['text'] for v in segments]):
                        v=segments[i-1]
                        result['hits'].append(dict(start=v['start_ms'],end=v['end_ms'],text=v['text'][:120]))
                    cursor=data.get('next')
                continue
            lines,_=texts(p)
            missing=0
            with lib.db() as db:
                indexed=dict(db.execute('select page,uid from source_page where path=? and h=?',(str(p),lib.key(p))))
            for i,line in enumerate(lines,1):
                cached=pages3._cached_page(indexed[i]) if i in indexed else None
                if cached and cached.get('text') and cached['text']!=line:
                    lines[i-1]=line+'\n'+cached['text']
                if not lines[i-1].strip():
                    missing+=1
            if missing:
                result['warning']=f'{missing} 页没有可检索文字'
            for n in locate(query,lines):
                snippet=' '.join(lines[n-1].split())
                result['hits'].append(dict(page=n,text=snippet[:110]))
        except Exception as exc:
            result['warning']=str(exc)[:160]
    return dict(results=output)


def media(d, p):
    import speech
    a,b = int(d.get('start',0)),int(d.get('end',0))
    if a < 0 or b < 0 or (b and b <= a):
        raise ValueError('时间区间无效')
    data = speech.read_media(catalog.rel(p),start_ms=a,end_ms=b,raw=True,visual=False,limit=1)
    duration = data.get('duration_ms',0)
    if (a or b) and not duration:
        raise ValueError(data.get('warning') or '需要先索引音视频才能校验时间范围')
    if duration and (a >= duration or b > duration):
        raise ValueError('时间范围超出音视频时长')
    return dict(media=True, duration=duration, warning=data.get('warning') or '',
                state=data.get('state'))


def estimate(c, mode, count, chars):
    # Only completed, dated full jobs contribute an observed wall-time range.
    rates = []
    if mode != 'lite':
        for row in c.execute("""select j.id,j.created,count(*) from job j join unit u on u.j=j.id
                where j.mode=? group by j.id order by j.created desc limit 60""",(mode,)):
            report = source.root / 'Reports' / row[0] / '覆盖检查.json'
            if not report.is_file():
                continue
            try:
                metadata = json.loads(report.read_text('utf8'))
                duration = report.stat().st_mtime - row[1]
                if not metadata.get('pending') and not metadata.get('chapter_gaps') and 1 < duration < 86400:
                    rates.append(duration/row[2])
            except (OSError,ValueError):
                continue
    return dict(history=len(rates), minutes=round(statistics.median(rates)*count/60,1) if len(rates)>=3 else None,
                chars=chars)


def inspect(d):
    import library3 as lib
    p = resolve(d['path'])
    if p.suffix.lower() in catalog.MEDIA:
        if d.get('mode') == '轻量直读':
            raise ValueError('音视频需要自动、深度或严格模式')
        return media(d,p)
    total = lib.length(p)
    if not total:
        raise ValueError('文档没有可读页')
    if d['op']=='validate':
        spec=d.get('range','')
        outline=chapters(*texts(p)) if '章' in spec else []
        return dict(total=total,jobs=[dict(first=a,last=b) for a,b in ranges(spec,total,outline)])
    lines,toc = texts(p)
    sections = chapters(lines,toc)
    result = dict(total=total,chapters=sections, guessed=not toc or any(_SLIDE.match(t) for _,t,_ in toc), visual=lib.visual(p))
    if d['op']=='outline':
        return dict(result,hits=locate(d['query'],lines) if d.get('query') else [])
    spans = ranges(d.get('range',''),total,sections)
    chosen = [n for a,b in spans for n in range(a,b+1)]
    requested = MODES[d['mode']]
    pages, jobs = [], []
    with lib.db() as c:
        h = lib.key(p)
        indexed = {r[0] for r in c.execute('select page from source_page where path=? and h=?',(str(p),h))}
        # Match the same source revision as full_prepare. A prior review and
        # a portable card are independent of a new task's selected depth.
        history = {}
        for page, checked, portable in c.execute("""
                select page, checked, json_extract(card,'$.portable')=1
                       and coalesce(json_extract(card,'$.doubts'),'')=''
                from unit where name=? and h=? and card is not null
                order by rowid desc""", (str(p.relative_to(lib.docs)),h)):
            if page not in history or (checked and not history[page][0]):
                history[page] = (bool(checked), bool(checked and portable))
        for a,b in spans:
            decision,tiers,report = adaptive_summary.plan(lib,[p],[],a,b,d['goal'], all_sections=True)
            mode = decision if requested=='auto' else requested
            jobs.append(dict(first=a,last=b,mode=mode))
            name = str(p.relative_to(lib.docs))
            prior = {} if mode=='lite' or d.get('force_recheck') else lib.reviewed_pages(
                c, [(name,h,n) for n in range(a,b+1)])
            for n,(risk,reason) in enumerate(report['page_risks'],a):
                depth = tiers[n-a] if requested=='auto' else mode
                if depth=='balanced' and risk=='lite':
                    reason += '，随章节或目标深入分析'
                reviewed, portable = history.get(n, (False, False))
                candidate = prior.get((name,h,n))
                certified = bool(candidate and candidate.strict and (not result['visual'] or candidate.row['route']=='image'))
                other = bool(candidate and depth!='strict' and (candidate.image_checked or candidate.row['route']=='text'))
                pages.append(dict(n=n,depth=depth,risk=risk,reason=reason,indexed=n in indexed,
                                  analyzed=n in history, reviewed=reviewed, portable=portable,
                                  certified=certified,reusable=certified or other,
                                  contextual=bool((certified or other) and not json.loads(candidate.row['card']).get('portable'))))
        estimate_data = estimate(c,jobs[0]['mode'],len(chosen),sum(len(lines[n-1]) for n in chosen))
    return dict(result,pages=pages,jobs=jobs,estimate=estimate_data)


def dispatch(d):
    op = d['op']
    if op=='topic':
        return topic(d)
    if op=='count':
        import library3 as lib
        return dict(total=lib.length(resolve(d['path'])))
    if op=='profiles':
        return profiles()
    if op=='files':
        return dict(files=inventory(d['course']),**profiles())
    if op in ('save','delete'):
        return update_profile(d)
    if op in ('course','recent'):
        return preferences(d)
    if op not in ('plan','outline','validate'):
        raise ValueError('未知操作')
    return inspect(d)
