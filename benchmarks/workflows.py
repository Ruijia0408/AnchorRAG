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


if __name__=='__main__':
    main()
