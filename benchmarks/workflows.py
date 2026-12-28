"""Behavioral checks with synthetic tasks. Does not grade generated explanations."""
from run import budget, isolated, save, sha
import json


def main():
    out, db = isolated('workflow')
    import library3 as lib
    import personal
    import rag
    folder = db.DOCS/'Demo'
    folder.mkdir()
    checks = {}

    def check(key, passed):
        checks[key] = bool(passed)
        save(out/'checks.json',checks)
        if not passed:
            print('failed',key)

    facts = ['雪松观察站每周一更新温度记录，数据由值班人员手动录入。',
             '海棠监测站使用自动采样器，在降雨时加密采集河水样本。',
             '枫林测量站只在清晨校准仪器，异常情况记入工作日志。']
    for n, text in enumerate(facts):
        (folder/f'{n}.md').write_text(text, encoding='utf8')
    other = db.DOCS/'Other'
    other.mkdir()
    (other/'same.txt').write_text(facts[0],encoding='utf8')
    budget()
    hits = rag.search('雪松观察站',scope='Demo',check_image=False)['hits']
    check('限定课程及同文隔离',hits and all(h['file'].startswith('Demo') and not h.get('same_text_sources') for h in hits))
    goal='整理实验观测资料'
    task=lib.full_start('Demo',goal)
    job=task['job']
    check('完整文件范围',task['total']==len(facts))
    for _ in range(10):
        state=lib.full_status(job)
        if not state['prepare']['pending']:
            break
        lib.full_prepare(job,amount=1)
    check('分段准备',not state['prepare']['pending'])
    check('未读时阻断最终导出',lib.full_report(job,overview='尚未就绪').get('blocked'))
    cursor=1
    read=[]
    while cursor:
        part=lib.full_read(job,cursor,amount=1)
        for entry in part['units']:
            n=entry['unit']
            if entry.get('required'):
                lib.page_image(job,n)
            body=facts[n-1]
            read.append(entry.get('text','').strip())
            saved=lib.save_batch(job,'analysis',[dict(unit=n,note=body,points=[body],chapter='观测',
                                                       doubts='复查更新周期' if n==1 else '')])
            check(f'保存卡片{n}',not saved['retry'])
        cursor=part['next']
        if cursor and cursor<=len(read):
            raise ValueError('Cursor did not advance')
    check('原文顺序及游标', read==facts)
    again=lib.full_start('Demo',goal)
    check('重入任务及进度',again['job']==job and not again['analysis']['pending'])
    check('疑点触发复核',again['review']['pending']>0)
    check('恢复时显示疑点',again.get('unresolved')==dict(count=1,units=[1]))
    lib.full_read(job,1,amount=1,stage='review')
    accepted=lib.save_batch(job,'review',[dict(unit=1,accept=True)])
    resumed=lib.full_status(job)
    check('接受原卡仍保留疑点',not accepted['retry'] and 1 not in resumed['review']['next']
          and resumed.get('unresolved')==dict(count=1,units=[1]))
    pending=lib.revisit(job,1,1)['review']['next']
    for n in pending:
        lib.full_read(job,n,amount=1,stage='review')
        lib.save_batch(job,'review',[dict(unit=n,note=facts[n-1],points=[facts[n-1]],chapter='观测')])
    check('复核完成',lib.full_status(job)['review']['pending']==0)
    check('改卡后疑点清零',lib.full_status(job).get('unresolved')==dict(count=0,units=[]))
    lib.chapter_save(job,1,2,'上篇','雪松和海棠的采样记录')
    check('章节缺口拦截',lib.full_report(job,overview='汇总').get('blocked'))
    lib.chapter_save(job,3,3,'下篇','枫林的校准规则')
    report=lib.full_report(job,overview='三个实验站的记录。')
    check('导出及覆盖检查',not report.get('blocked') and not report['pending'] and not report['chapter_gaps'])
    (folder/'0.md').write_text('替换后的文件。',encoding='utf8')
    try:
        lib.full_read(job,1,stage='source')
    except ValueError:
        check('过期任务拒绝复用',True)
    else:
        check('过期任务拒绝复用',False)
    for project, body in [('SampleA','温度传感器换成了橙色外壳。'),('SampleB','海水盐度检测需要新的采样瓶。')]:
        r=personal.memory_save('experience','设备清单'+project,body, project=project,source='synthetic test')
        check('模拟经验写入'+project,r['status']=='saved')
    check('通用查询不带项目',not personal.recall('温度传感器')['hits'])
    result=personal.recall('温度传感器',project='SampleA')['hits']
    check('按项目检索',result and all(x['project']=='SampleA' for x in result))
    if result:
        rid=result[0]['id']
        info=personal.memory_get(rid)
        personal.memory_update(rid,info['version'],body='橙色外壳更换完成。')
        try:
            personal.memory_delete(rid,info['version'])
        except ValueError:
            check('旧版本不能删除',True)
        else:
            check('旧版本不能删除',False)
    save(out/'complete.json',dict(checks=len(checks),sha=sha(out/'checks.json')))
    print(json.dumps(checks,ensure_ascii=False))


def card_equations():
    """Explicitly distinguish unresolved transcriptions from an explained rewrite."""
    out,db=isolated('equations')
    import library3 as lib
    folder=db.DOCS/'Equations'
    folder.mkdir()
    pairs=[('U=-3.5','U=3.5'),('y=x²','y=x_2'),('P=1/3','P=1/2'),('z=√3','z=√2'),
           ('v=20','v=20'),('m=a²','m=a^{2}'),('t=−3','t=-3'),('u=1','w=2'),
           ('x=1/2','x=0.5')]
    for j,(src,_) in enumerate(pairs):
        (folder/f'{j}.txt').write_text(f'例题{j}。\n{src}',encoding='utf8')
    budget()
    job=lib.full_start('Equations','整理等式')['job']
    lib.full_prepare(job,amount=12)
    def status():
        return lib.full_status(job)['unresolved']['units']
    def submit(stage,cards):
        result=lib.save_batch(job,stage,cards)
        if result['retry']:
            raise RuntimeError(result['retry'])
        return [x['unit'] for x in result.get('warnings',[])]
    lib.full_read(job,1,amount=12)
    cards=[dict(unit=i,note='核对公式',points=['条件'],formulas=[h],portable=True)
           for i,(_,h) in enumerate(pairs,1)]
    cards[0]['formulas'].append('U=-3.5')
    results=dict(warnings=submit('analysis',cards),draft=status())
    lib.full_read(job,1,amount=12,stage='review')
    submit('review',[dict(unit=i,accept=True) for i in range(1,10)])
    results['accepted']=status()
    lib.revisit(job,1,4)
    lib.full_read(job,1,amount=4,stage='review')
    submit('review',[dict(c,formulas=[pairs[c['unit']-1][0]]) for c in cards[:4]])
    results['corrected']=status()
    lib.revisit(job,9,9)
    lib.full_read(job,9,amount=1,stage='review')
    submit('review',[dict(cards[-1],reason='已复核，二分之一等于零点五')])
    results['explained']=status()
    save(out/'results.json',results)
    print(results)
    expected=[1,2,3,4,9]
    if results!=dict(warnings=expected,draft=expected,accepted=expected,corrected=[9],explained=[]):
        raise RuntimeError('Unexpected formula review state')
    save(out/'complete.json',dict(sha=sha(out/'results.json')))


def repeated_context():
    """The same follow-up sentence can refer to different preceding conditions."""
    out,db=isolated('continuations')
    import library3 as lib
    folder=db.DOCS/'Contexts'
    folder.mkdir()
    tails=['按上页条件计算本次实验的温差。','由上式可得实验结果，继续推导。',
           'Use the previous page to determine the sampling period.','温度计用于测量温度。']
    for i,tail in enumerate(tails):
        for j in range(2):
            first=f'第{i+1}组。实验初温为{10+j}度。'
            (folder/f'{i}-{j}.txt').write_text(first.ljust(3499,'甲')+'\n'+tail,encoding='utf8')
    goal='对照不同实验条件'
    job=lib.full_start('Contexts',goal)['job']
    for _ in range(10):
        budget()
        lib.full_prepare(job,amount=4)
        if not lib.full_status(job)['prepare']['pending']:
            break
    state=lib.full_start('Contexts',goal)
    if state['prepare']['pending'] or state['total']!=16:
        raise RuntimeError('Incomplete preparation')
    cursor=1
    entries=[]
    while cursor:
        chunk=lib.full_read(job,cursor,amount=3)
        entries.extend(chunk['units'])
        if chunk['next'] and chunk['next']<=cursor:
            raise RuntimeError('Stalled cursor')
        cursor=chunk['next']
    counts=[sum(x['page']==2 and x['text'].strip()==tail for x in entries) for tail in tails]
    linked=sum(x.get('previous_unit')==x['unit']-1 for x in entries if x['page']==2)
    stats=dict(counts=counts,linked=linked,duplicates=state['duplicates'],read=len(entries))
    save(out/'counts.json',stats)
    if counts!=[2,2,2,1] or linked!=6 or state['duplicates']!=1 or len(entries)!=15:
        raise RuntimeError('Dependent pages lost or independent duplicate not reused')
    save(out/'complete.json',dict(sha=sha(out/'counts.json')))
    print(stats)


def context_probes():
    """Scoped synthetic handouts with titles, worked examples and numeric distractors."""
    import time
    import pymupdf as pdf
    from pathlib import Path
    from run import sha
    out,db = isolated('context')
    import rag
    scope = db.DOCS/'ClassA'
    other = db.DOCS/'ClassB'
    scope.mkdir()
    other.mkdir()
    problems = [
        ('函数逼近','拉格朗日余项','截断误差的上界','在区间内取高阶导数绝对值的最大值'),
        ('电路分析','节点电压','未知电势的计算','对参考点之外的每个节点列电流方程'),
        ('光学测量','干涉条纹','暗纹位置的推导','光程差取半波长的奇数倍'),
        ('随机过程','转移矩阵','多步转移的计算','将一步矩阵连乘相应次数'),
        ('离散结构','最小生成树','选边次序的证明','跨越割的最轻边可被安全选取'),
        ('工程力学','悬臂梁','端点挠度的计算','两次积分再代入固定端边界条件')]
    tasks=[]
    for i,(title,subject,step,solution) in enumerate(problems):
        path=scope/f'unit{i}.pdf'
        with pdf.open() as doc:
            for line in (f'第{i+1}章 {title}',f'例题 {subject}。请给出{step}过程。',f'解答。{solution}。'):
                doc.new_page().insert_text((36,80),line,fontname='china-s',fontsize=14)
            doc.save(path)
        (other/f'{i}.txt').write_text(f'{subject}例题的答案仅用于另一个课程。',encoding='utf8')
        tasks.append(dict(group='context',query=f'{subject}例题的章节标题和下一页解答是什么？',
                          expected=path.name, page=2, header=title, solution=solution))
    units=[('MHz','兆赫'),('kHz','千赫'),('mV','毫伏'),('ms','毫秒'),('kPa','千帕'),('mA','毫安')]
    for i,(unit,alias) in enumerate(units):
        for number in (12,120):
            path=scope/f'cal{i}_{number}.txt'
            path.write_text(f'测试台校验记录，基准为 {number} {unit}，端口代号为 Q{i}X{number}。',encoding='utf8')
            tasks.append(dict(group='units',query=f'基准是{number}{alias}的端口代号是什么？',
                              expected=path.name,page=1))
    save(out/'cases.json',tasks)
    save(out/'meta.json',dict(models={p:sha(db.MODELS/p) for p in ('rank.onnx','bge.onnx')},
                              sources={p.name:sha(p) for p in db.ROOT.glob('*.py')}))
    budget()
    with db.open_db() as conn:
        if rag.sync(conn):
            raise RuntimeError('Fixture indexing warning')
    with (out/'rows.jsonl').open('x',encoding='utf8') as f:
        for item in tasks:
            budget()
            start=time.perf_counter()
            res=rag.search(item['query'],scope='ClassA',limit=1,check_image=False)
            hits=res['hits']
            context=res.get('context',[])
            hits=[dict(h,file=Path(h['file']).as_posix()) for h in hits]
            context=[dict(h,file=Path(h['file']).as_posix()) for h in context]
            top=bool(hits and hits[0]['file']=='ClassA/'+item['expected'] and hits[0]['page']==item['page'])
            row=dict(**item,top=top,seconds=time.perf_counter()-start,
                     scoped=all(h['file'].startswith('ClassA/') for h in hits+context),
                     results=[(h['file'],h['page']) for h in hits+context])
            if item['group']=='context':
                for field,page in [('header',1),('solution',3)]:
                    row[field+'_found']=any(h['file']=='ClassA/'+item['expected'] and h['page']==page and
                                              item[field] in h['text'] and h.get('source_id') for h in context)
            f.write(json.dumps(row,ensure_ascii=False)+'\n')
            f.flush()
            print(item['expected'],top,flush=True)
    save(out/'complete.json',dict(rows=len(tasks),sha=sha(out/'rows.jsonl')))


def review_fields():
    out,db=isolated('fields')
    import rag, pymupdf
    scope=db.DOCS/'Fixture'
    scope.mkdir()
    sites='梧桐 竹林 海湾 西山 东江 南门 白石 林海 月湖 云台 河口 青松'.split()
    tasks=[]
    for i,site in enumerate(sites):
        with pymupdf.open() as doc:
            for j in range(3):
                v=(f'{site}站第2轮的读数偏差为{5+i}%。' if i%2==0 else f'{site}站第2轮的到场率为{70+i}%。')
                t=[f'{site}站第1轮的读数偏差为2%。',v,f'{site}站第3轮的读数偏差为3%。'][j]
                doc.new_page().insert_text((32,60),t,fontname='china-s',fontsize=14)
            doc.save(scope/f'{i}.pdf')
        tasks.append((site+'站第2轮的读数偏差百分比是多少？',i%2==1,f'{i}.pdf',2))
        name=site+'设备公司'
        (scope/f'{i}.txt').write_text(name+('的创始人是林森。' if i%2==0 else '的注册资本为三万元。'),encoding='utf8')
        tasks.append((name+'的创始人是谁？',i%2==1,f'{i}.txt',1))
    budget()
    with db.open_db() as conn:rag.sync(conn)
    rows=[]
    for q,missing,file,page in tasks:
        budget()
        r=rag.search(q,scope='Fixture',check_image=False)
        rows.append([q,missing,r['evidence']['status']=='needs_review',any(Path(h['file']).name==file and h['page']==page for h in r['hits'])])

    save(out/'checks.json',rows)
    save(out/'complete.json',dict(rows=len(rows),sha=sha(out/'checks.json')))


def review_search():
    out,db=isolated('review')
    import rag,pymupdf
    f=db.DOCS/'Lab'
    f.mkdir()
    for i,(sub,desc) in enumerate([('离心机','旋转速度'),('天平','质量差'),('气压计','气体压强'),('干湿计','空气湿度')]):
        (f/f'sub{i}.txt').write_text(sub+'的用途是测定'+desc+'。',encoding='utf8')
    for i,val in enumerate(['1 kΩ','100 Ω','1 Ω','1000 kΩ','2 h','20 min','3.3 V','33 mV','100 °C','10 °C','36 km/h','10 km/h']):
        (f/f'm{i}.txt').write_text('标准读数为 '+val+'，仪器编号 Q'+str(i)+'。',encoding='utf8')
    with pymupdf.open() as doc:
        for line in ['第七章 动力学','例题12 飞轮的角动量推导','例题12（续）从力矩积分，未完待续','续上页 将初值代入，见下页','解答 角速度增量与作用时间成正比','第八章 统计']:
            doc.new_page().insert_text((32,60),line,fontname='china-s',fontsize=14)
        doc.save(f/'demo.pdf')
    budget()
    with db.open_db() as conn:rag.sync(conn)
    rows=[]
    for q,n in [('请分别说明离心机、天平和气压计的用途。',3),('请分别说明离心机、天平、气压计和干湿计的用途。',4),('如何测定旋转速度？另外，如何测量气体压强？还有，怎样测量空气湿度？',3),('飞轮的角动量推导例题12',1)]+[('标准读数为'+v+'的仪器编号是什么？',1) for v in ['1000欧姆','120分钟','3300毫伏','100摄氏度','10米每秒']]:
        budget()
        r=rag.search(q,scope='Lab',limit=n,check_image=False)
        rows.append([q,[x['file'].split('\\')[-1] for x in r['hits']],[x['page'] for x in r['hits']+r.get('context',[])],r.get('subqueries',[])])
    print(json.dumps(rows,ensure_ascii=False))

    save(out/'checks.json',rows)
    save(out/'complete.json',dict(rows=len(rows),sha=sha(out/'checks.json')))


if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--equations']:
        card_equations()
    elif sys.argv[1:]==['--continuations']:
        repeated_context()
    elif sys.argv[1:]==['--fields']:
        review_fields()
    elif sys.argv[1:]==['--review-search']:
        review_search()
    elif sys.argv[1:]==['--context']:
        context_probes()
    else:
        main()
