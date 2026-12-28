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
    pending=again['review']['next']
    for n in pending:
        lib.full_read(job,n,amount=1,stage='review')
        lib.save_batch(job,'review',[dict(unit=n,note=facts[n-1],points=[facts[n-1]],chapter='观测')])
    check('复核完成',lib.full_status(job)['review']['pending']==0)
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


if __name__=='__main__':
    import sys
    if sys.argv[1:]==['--context']:
        context_probes()
    else:
        main()
