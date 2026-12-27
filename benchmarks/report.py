"""Offline scoring. Pass completed evaluation directories by name under ANCHORRAG_BENCH."""
import argparse
from collections import Counter
from contextlib import closing
from html import escape
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from statistics import mean, median
from run import metrics, sha, save

LABELS = dict(cmrc='中文阅读',literal='原文片段',formula='公式定位',application='应用场景',
              cross='双证据',outside='无关问题',missing='缺失数据',bar='柱状图',table='表格',
              line='折线图',scan='公式转录',tts='合成语音',reference='附带录音',video='视频定位')
GROUPS = dict(cmrc=dict(cmrc=100),course=dict(literal=100,application=100,formula=100,
              cross=50,outside=25,missing=25),vision=dict(bar=4,table=4,line=2,scan=10),
              extract=dict(bar=4,table=4,line=2),media=dict(tts=25,reference=4,video=25))


def read(p):
    return json.loads(p.read_bytes())


def load_run(folder, kind):
    done = read(folder/'complete.json')
    path = folder/'rows.jsonl'
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    if done != dict(sha=sha(path), rows=len(rows)) or Counter(x['group'] for x in rows)!=GROUPS[kind]:
        raise ValueError('Incomplete or altered results')
    meta = read(folder/'meta.json')
    cases = read(folder/'cases.json')
    if kind in ('course','cmrc'):
        if sha(folder/'cases.json')!=meta['cases'] or kind!=meta['suite']:
            raise ValueError('Case hash or suite mismatch')
        for row in rows:
            if any(row['scores'].get(k)!=v for k,v in metrics(row['gold'],row['ranked']).items()):
                raise ValueError('Score mismatch')
    if kind in ('extract','vision') and meta['protocol']!=('extract' if kind=='extract' else 'structured'):
        raise ValueError('Vision protocol mismatch')
    if kind=='media':
        if [(x['file'],x['group']) for x in rows if 'file' in x]!=[(x['file'],x['group']) for x in cases]:
            raise ValueError('Recording mismatch')
        keys = [r.get('file',r.get('time')) for r in rows]
    else:
        if len(rows)!=len(cases) or any(any(r[k]!=v for k,v in c.items()) for c,r in zip(cases,rows)):
            raise ValueError('Case mismatch')
        keys = [r.get('id',r.get('file')) for r in rows]
    if len(set(keys))!=len(keys):
        raise ValueError('Duplicate observations')
    return rows,meta


def lexical(folder, rows, meta):
    from rank_bm25 import BM25Plus
    path = folder/'data/knowledge.sqlite'
    wal=Path(str(path)+'-wal')
    if path.resolve()!=path or (wal.exists() and wal.stat().st_size):
        raise ValueError('Requires a closed, local evaluation database')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        chunks=db.execute('select path,page,body from origin join vec using(id) order by path,page,part').fetchall()
    if len(chunks)!=meta['chunks'] or any(Path(p).parent!=folder/'data/Documents/Eval' for p,_,_ in chunks):
        raise ValueError('Unexpected corpus')
    def terms(s):
        return re.findall(r'[a-z0-9_]+|[\u3400-\u9fff]',s.lower())+re.findall(r'(?=([\u3400-\u9fff]{2}))',s)
    bm=BM25Plus([terms(s) or [''] for _,_,s in chunks],delta=0)
    keys=[f'{Path(p).name}#{page}' for p,page,_ in chunks]
    indexed=set(keys)
    for row in rows:
        if not set(row['gold']).issubset(indexed):
            raise ValueError('Unindexed target page')
        row['linked']=sum(k in indexed for k in row['ranked'])
        scores=bm.get_scores(terms(row['query']))
        row['bm']=[keys[i] for i in sorted(range(len(keys)),key=lambda i:-scores[i])[:5] if scores[i]>0]
        row['base']=metrics(row['gold'],row['bm'])


def pct(v):
    return f'{100*v:.1f}%' if v is not None else '—'


def latency(rows):
    times=sorted(r['seconds'] for r in rows)
    return [round(median(times),3),round(times[math.ceil(.95*len(times))-1],3),
            round(max(r['peak'] or 0 for r in rows)/2**20)]


def retrieval(rows):
    def avg(key, field='scores'):
        return mean(r[field][key] for r in rows)
    a={k:avg(k) for k in ('hit1','hit3','hit5','recall5','complete5','mrr5','ndcg5')}
    if 'answer5' in rows[0]['scores']:
        a['answer5']=avg('answer5')
    diffs=[r['scores']['complete5']-r['base']['complete5'] for r in rows]
    return dict(n=len(rows),**a,bm1=avg('hit1','base'),bm5=avg('complete5','base'),
                wins=diffs.count(1),losses=diffs.count(-1))


def table(header, data):
    def tr(row,tag):
        return '<tr>'+''.join(f'<{tag}>{escape(str(x))}</{tag}>' for x in row)+'</tr>'
    return '<div class="scroll"><table><thead>'+tr(header.split(),'th')+'</thead><tbody>'+''.join(
        tr(r,'td') for r in data)+'</tbody></table></div>'


def choose(rows,*groups):
    return [r for r in rows if r['group'] in groups]


def analyze(rows):
    groups={LABELS[k]:choose(rows,k) for k in ('cmrc','literal','formula','application','cross')}
    for k,title in [('请分别','双证据 · 名称'),('需要','双证据 · 场景')]:
        groups[title]=[r for r in choose(rows,'cross') if r['query'].startswith(k)]
    for ext in ('txt','md','docx','pdf'):
        groups['场景 · '+ext]=[r for r in choose(rows,'application') if ('.'+ext+'#') in r['gold'][0]]
    data={k:retrieval(rs) for k,rs in groups.items() if rs}
    html=table('检索任务 题数 首位 前3 前5 召回@5 全齐@5 MRR@5 nDCG@5 含目标串 BM首位 BM全齐 混合胜/负',
               [[k,x['n'],*[pct(x.get(a)) for a in ('hit1','hit3','hit5','recall5','complete5','mrr5','ndcg5',
                 'answer5','bm1','bm5')],f"{x['wins']}/{x['losses']}"] for k,x in data.items()])
    neg=[]
    for key in ('outside','missing'):
        rs=choose(rows,key)
        neg.append([LABELS[key],len(rs),sum(bool(r['ranked']) for r in rs),
                    sum(not r['ranked'] and not r['error'] for r in rs),sum(bool(r['warnings']) for r in rs)])
    html+=table('无答案组 题数 有候选 正常空结果 有警告',neg)
    probes={}
    for key,label in [('plot','图表合计'),('bar','柱状图'),('line','折线图'),('table','表格'),
                      ('scan','公式转录'),('extract','对照 · 先抄再算')]:
        rs=[r for r in rows if r.get('arm')==key or
            (r.get('arm')=='vision' and (r['group']==key or key=='plot' and r['group']!='scan'))]
        if not rs:
            continue
        def mark(start,end):
            vals=[v for r in rs for v in r['correct'][start:end]]
            return f'{sum(vals)}/{len(vals)}'
        probes[label]=[len(rs),mark(0,None),*([mark(0,3),mark(3,4),mark(4,5)] if key!='scan' else ['—']*3),
                       sum(all(r['correct']) for r in rs),sum(r['error'] for r in rs)]
    html+=table('视觉任务 图数 正确项 读数 找最大值编号 求差 整图全对 输出异常',[[k,*v] for k,v in probes.items()])
    speech=[]
    for label,rs in [('合成普通话',choose(rows,'tts'))]+[(r['file'],[r]) for r in choose(rows,'reference')]:
        n=sum(r['chars'] for r in rs)
        e=sum(r['errors'] for r in rs)
        speech.append([label,len(rs),n,e,pct(e/n),sum(r['empty'] for r in rs)])
    html+=table('语音 样本 字符数 编辑距离 CER 空转写',speech)
    vid=choose(rows,'video')
    video=[len(vid),sum(not r['offset'] for r in vid),sum(r['subtitle'] for r in vid),max(r['offset'] for r in vid)]
    html+=table('视频采样点 命中目标帧 字幕与起止时间正确 最大帧偏差(ms)',[video])
    return html,dict(retrieval=data,negative=neg,vision=probes,audio=speech,video=video)



def details(rows):
    items=[]
    for r in rows:
        if 'ranked' in r:
            title=r['query']
            target='、'.join(r['gold']) or '无答案'
            actual='、'.join(r['ranked']) or '空'
            if r['error']:
                actual='调用异常'
            if r['answers']:
                target+=' ｜ '+' / '.join(r['answers'])
                actual+=('（含目标串）' if r['scores']['answer5'] else '（未见目标串）')
            actual+=' ｜ BM25 '+('、'.join(r['bm']) or '空')
            flagged=r['error'] or not r['scores'].get('complete5',r['scores'].get('empty')) or \
                not r['scores'].get('answer5',1) or not r['scores'].get('hit1',1)
        elif 'correct' in r:
            title=r['file']
            target=str(r['gold'])
            actual=' '.join(r['output'].split())
            flagged=not all(r['correct'])
        elif 'errors' in r:
            title=r['file']
            target=r.get('reference',str(r['chars'])+' 字符')
            actual=r.get('hypothesis','')+f"（编辑距离 {r['errors']}）"
            flagged=r['errors']>0
        else:
            title='视频'
            target=str(r['time'])
            actual=str(r['actual_ms'])+(' 字幕命中' if r['subtitle'] else ' 字幕异常')
            flagged=r['offset'] or not r['subtitle']
        group='抄录对照' if r.get('arm')=='extract' else LABELS[r['group']]
        items.append(f'<tr class="{"flag" if flagged else "pass"}">'+''.join(
            '<td>'+escape(str(v))+'</td>' for v in (group,r['split'],title,target,actual))+'</tr>')
    return ''.join(items)


def main():
    parser=argparse.ArgumentParser()
    for arm in (*GROUPS,'workflow'):
        parser.add_argument('--'+arm, required=arm not in ('extract','workflow'))
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--compare',type=Path)
    parser.add_argument('--helper',action='append',default=[],help='Audited extra non-application file in one snapshot')
    args=parser.parse_args()
    base=Path(os.environ['ANCHORRAG_BENCH']).resolve(strict=True)
    def locate(key):
        name=getattr(args,key)
        path=(base/name).resolve(strict=True)
        if path.parent!=base or path.name!=name or not name.startswith(('vision' if key=='extract' else key)+'-'):
            raise ValueError('Expected a single run name')
        return path
    rows=[]
    meta={}
    timing=[]
    for key in GROUPS:
        if not getattr(args,key):
            continue
        folder=locate(key)
        data,m=load_run(folder,key)
        meta[key]=m
        if key in ('course','cmrc'):
            lexical(folder,data,m)
            timing.append([key,f"{m['indexed']}/{m['files']}",m['chunks'],round(m['index_seconds'],2),
                           *latency(data),sum(r['valid'] for r in data),sum(r['linked'] for r in data),sum(len(r['ranked']) for r in data),
                           sum(bool(r['warnings']) for r in data),sum(r['error'] for r in data)])
        elif key!='media':
            timing.append([key,'—','—','—',*latency(data),'—','—','—','—',sum(r['error'] for r in data)])
        rows.extend(dict(r,arm=key) for r in data)
    # Only accept different inventories when all modules in this clean export
    # match both runs and every extra helper is explicitly acknowledged.
    expected={p.name:sha(p) for p in Path(__file__).resolve().parents[1].glob('*.py')}
    if meta['course']['sources']!=meta['cmrc']['sources']:
        for name in ('course','cmrc'):
            inventory=meta[name]['sources']
            if not expected or any(inventory.get(k)!=v for k,v in expected.items()):
                raise ValueError('Source snapshot mismatch')
        extras=(set(meta['course']['sources'])|set(meta['cmrc']['sources']))-set(expected)
        if not extras or extras!=set(args.helper):
            raise ValueError('Unexpected additional files in source snapshot')
    for k in ('version','batch','models'):
        if meta['course'][k]!=meta['cmrc'][k]:
            raise ValueError('Different retrieval configurations')
    if args.extract:
        def charts(arm):
            return [(r['file'],r['gold']) for r in rows if r['arm']==arm and r['group']!='scan']
        if meta['vision']['files']!=meta['extract']['files'] or charts('vision')!=charts('extract'):
            raise ValueError('Different chart conditions')
    summary=dict(meta=meta,performance=timing,runs={k:getattr(args,k) for k in GROUPS})
    parts=[]
    for split,title in [('all','全部'),('dev','开发组'),('holdout','留出组')]:
        content,summary[split]=analyze([r for r in rows if split=='all' or r['split']==split])
        parts.append(f'<details {"open" if split=="all" else ""}><summary>{title}</summary>{content}</details>')
    parts.append('<h2>运行开销与来源检查</h2>'+table(
        '任务 入库 块 建库(s) 中位(s) P95(s) 峰值(MiB) 文件及编号 索引页存在 候选数 有警告 异常',timing))
    if args.helper:
        summary['extra_helpers']=args.helper
        parts.append('<p>已核对两次检索的全部正式模块。额外辅助文件为 '+escape(', '.join(args.helper))+'</p>')
    if args.workflow:
        folder=locate('workflow')
        checks=read(folder/'checks.json')
        if read(folder/'complete.json')!=dict(checks=len(checks),sha=sha(folder/'checks.json')):
            raise ValueError('Incomplete workflow checks')
        summary['runs']['workflow']=args.workflow
        summary['checks']=checks
        parts.append(f'<details><summary>流程检查 · {sum(checks.values())}/{len(checks)}</summary>'+
                     table('检查项 结果',[[k,'通过' if v else '失败'] for k,v in checks.items()])+'</details>')
    if args.compare:
        prev=read(args.compare)
        if any(prev['meta'][k]['cases']!=meta[k]['cases'] for k in ('course','cmrc')):
            raise ValueError('Cannot compare different question sets')
        delta=[]
        for k,x in summary['all']['retrieval'].items():
            delta.append([k,*[f"{(x[m]-prev['all']['retrieval'][k][m])*100:+.1f}" for m in ('hit1','complete5','ndcg5')]])
        parts.append('<h2>检索变化 · 百分点</h2>'+table('分组 首位 全齐@5 nDCG@5',delta))
        summary['changes']=delta
    template=Path(__file__).with_name('template.html').read_text('utf8')
    page=template.replace('@@VERSION@@',escape(meta['course']['version'])).replace('@@TABLES@@',''.join(parts))
    stats=summary['all']
    retrieval_stats=stats['retrieval']
    cards=[('公开阅读 · 首位',pct(retrieval_stats['中文阅读']['hit1'])),
           ('应用题 · 首位',pct(retrieval_stats['应用场景']['hit1'])),
           ('双场景 · 全齐@5',pct(retrieval_stats['双证据 · 场景']['complete5'])),
           ('图表 · 正确项',stats['vision']['图表合计'][1]),
           ('扫描公式 · 正确项',stats['vision']['公式转录'][1]),
           ('合成语音 · CER ↓',stats['audio'][0][4])]
    page=page.replace('@@CARDS@@',''.join(f'<article><strong>{v}</strong>{k}</article>' for k,v in cards))
    if any((p/'.git').exists() or (p/'knowledge.sqlite').exists()
           for p in args.out.resolve().parents):
        raise ValueError('Use an external report folder')
    args.out.mkdir(parents=True,exist_ok=False)
    save(args.out/'summary.json',summary)
    (args.out/'report.html').write_text(page.replace('@@ROWS@@',details(rows)),encoding='utf8')


if __name__=='__main__':
    main()
