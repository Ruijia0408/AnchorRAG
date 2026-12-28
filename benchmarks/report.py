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
import sys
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


FOCUS = dict(pairs=dict(cross=50, application=10),
             evidence=dict(outside=25, missing=25, literal=10, application=10, formula=10),
             contrast=dict(fresh_pairs=10,recorded=10,unrecorded=10),
             chart=dict(bar=4,table=4,line=2), fresh=dict(bar=4,table=4,line=2))


def load_run(folder, kind):
    done = read(folder/'complete.json')
    path = folder/'rows.jsonl'
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    if done != dict(sha=sha(path), rows=len(rows)) or Counter(x['group'] for x in rows)!=(FOCUS[kind] if kind in FOCUS else GROUPS[kind]):
        raise ValueError('Incomplete or altered results')
    meta = read(folder/'meta.json')
    cases = read(folder/'cases.json')
    if kind in ('pairs','evidence','contrast'):
        # The first pairs run predates the focus field. Its full group counts,
        # case hash and every query and target are still checked against baseline.
        if meta.get('focus')!=kind and not (kind=='pairs' and 'focus' not in meta):
            raise ValueError('Wrong retrieval probe')
        kind='course'
    if kind in ('chart','fresh') and meta['protocol']!=('chart' if kind=='chart' else 'structured'):
        raise ValueError('Wrong chart protocol')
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


def compare_p0(argv):
    parser=argparse.ArgumentParser(description='Compare matched P0 probes in isolated output directories')
    kinds=dict(baseline='course', vision='vision', chart='chart', direct='fresh', fresh='chart',
               pairs='pairs', before='contrast', after='contrast', evidence='evidence')
    for k in (*kinds,'out'):
        parser.add_argument('--'+k,type=Path,required=True)
    args=parser.parse_args(argv)
    if any((p/'.git').exists() or (p/'knowledge.sqlite').exists() for p in args.out.resolve().parents):
        raise ValueError('Choose an external report folder')
    runs={}
    meta={}
    for k,kind in kinds.items():
        folder=getattr(args,k).resolve(strict=True)
        data,m=load_run(folder,kind)
        runs[k]={r.get('id',r.get('file')):r for r in data}
        meta[k]=dict(name=folder.name,sha=sha(folder/'rows.jsonl'))
        if k=='baseline':
            models=m['models']
        if k=='vision':
            weights=m['files']
        if 'models' in m and m['models']!=models:
            raise ValueError('Retrieval weights differ')
        if 'files' in m and 'protocol' in m:
            if m['files']!=weights or bool(m.get('fresh'))!=(k in ('direct','fresh')):
                raise ValueError('Visual configuration differs')
    sections=[]
    scores=[]
    for left,right in [('vision','chart'),('direct','fresh'),('baseline','pairs'),
                       ('before','after'),('baseline','evidence')]:
        for key,r in runs[right].items():
            ref=runs[left][key]
            if any(ref.get(f)!=r.get(f) for f in ('query','prompt','gold','group','answers','split')):
                raise ValueError('Mismatched probe '+key)
    pairs=runs['pairs']
    groups=[
        ('图表 · 原题','vision','chart',list(runs['chart'])),
        ('图表 · 新数值','direct','fresh',list(runs['fresh'])),
        ('双证据 · 全部','baseline','pairs',[i for i in pairs if i.startswith('pair-')]),
        ('双证据 · 名称','baseline','pairs',[i for i in pairs if i.startswith('pair-') and int(i[-1])%2==0]),
        ('双证据 · 场景','baseline','pairs',[i for i in pairs if i.startswith('pair-') and int(i[-1])%2]),
        ('单问对照','baseline','pairs',[i for i in pairs if i.startswith('application-')])]
    for group,title in [('fresh_pairs','新配对'),('unrecorded','缺失轮次'),('recorded','已记录轮次')]:
        groups.append((title,'before','after',[k for k,r in runs['after'].items() if r['group']==group]))
    for group in ('outside','missing','literal','application','formula'):
        groups.append((LABELS[group],'baseline','evidence',[k for k,r in runs['evidence'].items() if r['group']==group]))
    for title,left,right,ids in groups:
        observed=[]
        is_chart=right in ('chart','fresh')
        is_review=right=='evidence' or (right=='after' and title!='新配对')
        metric='正确项' if is_chart else '提示复核' if is_review else '前五全齐'
        def marks(row):
            if is_chart:
                return row['correct']
            if is_review:
                return [row.get('evidence',{}).get('status')=='needs_review']
            return [row['scores']['complete5']]
        def value(row):
            if is_chart:
                return ' '.join(row['output'].split())
            if is_review:
                if row['error']:
                    return '调用异常'
                return '需复核' if marks(row)[0] else '未提示'
            return '、'.join(row['ranked'])
        for name in (left,right):
            raw=[runs[name][i] for i in ids]
            observed.append([v for r in raw for v in marks(r)])
        a,b=observed
        errors=[sum(bool(runs[name][i]['error']) for i in ids) for name in (left,right)]
        if is_review and any(errors):
            raise ValueError('Cannot count a failed search as an evidence judgement')
        median_seconds=[round(median(runs[x][i]['seconds'] for i in ids),3) for x in (left,right)]
        scores.append([title,metric,len(b),sum(a),sum(b),f'{100*(sum(b)-sum(a))/len(b):+.1f}',
                       sum(y>x for x,y in zip(a,b)),sum(y<x for x,y in zip(a,b)),*median_seconds,*errors])
        examples=[]
        for i in ids:
            old,new=runs[left][i],runs[right][i]
            target=new['gold'] or '无答案'
            examples.append([i,new.get('query',title),target,value(old),value(new)])
        sections.append('<details><summary>'+escape(title)+'</summary>'+
                        table('编号 问题 预期来源或数值 原结果 新结果',examples)+'</details>')
    intro = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AnchorRAG · 三项优先优化实测</title><style>
body{margin:3vw auto;padding:0 4vw;max-width:1350px;background:#f2f6f6;color:#143443;font:16px/1.7 system-ui}
b,summary{color:#00685c}summary{cursor:pointer;font-weight:600;padding:9px}
.scroll{overflow:auto;background:white;border-radius:10px;margin:14px 0}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}
td,th{padding:9px;text-align:right;white-space:nowrap;border-bottom:1px solid #dde6e7}
th{background:#d6e9e6}td:first-child,th:first-child{text-align:left}
details td{white-space:normal;text-align:left;min-width:140px;overflow-wrap:anywhere}
details td:nth-child(2){min-width:245px}tr:hover{background:#eff8f7}</style>
<b>ANCHORRAG　/　第三阶段</b><h1>三项优先优化实测</h1>
<p>图表以子题计分，时间按整图计算。原结果为第二阶段结构化直接问答，新结果调用日用原图核验接口。
新数值沿用相同版式。双证据要求两页都出现在前五条，名称和场景是总行的细分。</p>
<p>提示复核统计明确的证据不足标记，旧版没有该字段。缺失轮次、无关问题和缺失数据应提示，其余有答案题关注误提示。
未提示不代表答案可靠。时间为调用中位秒数，未扣除首次加载，不含资源等待。
增加和减少按同题逐项计数，图表错误按整图计数。</p>"""
    page=intro+table('任务 指标 样本 原 新 变化(百分点) 增加 减少 原耗时 新耗时 原异常 新异常',scores)
    args.out.mkdir(parents=True,exist_ok=False)
    save(args.out/'comparison.json',dict(scores=scores,runs=meta))
    (args.out/'comparison.html').write_text(page+'<h2>逐项核查</h2>'+''.join(sections)+'</html>',encoding='utf8')


def quality(manifest, out):
    """Collect non-overlapping retrieval batches. No application or model imports."""
    from course import topics
    spec=read(manifest)
    baseline,meta=load_run(Path(spec['baseline']),'course')
    old={r['id']:r for r in baseline}
    targets={r['gold'][0]:topics_row for r,topics_row in
             zip(sorted(choose(baseline,'literal'),key=lambda x:x['id']),topics())}
    audit={}
    def collect(name,focus,total):
        data={}
        for folder in map(Path,spec[name]):
            m=read(folder/'meta.json')
            if m.get('focus')!=focus or m['models']!=meta['models'] or m['batch']!=meta['batch']:
                raise ValueError('Wrong probe configuration')
            cases=read(folder/'cases.json')
            raw=folder/'rows.jsonl'
            rows=list(map(json.loads,raw.read_bytes().splitlines()))
            if (sha(folder/'cases.json')!=m['cases'] or len(rows)!=len(cases) or
                    read(folder/'complete.json')!=dict(rows=len(rows),sha=sha(raw))):
                raise ValueError('Failed integrity check')
            audit[folder.name]=sha(raw)
            for c,r in zip(cases,rows):
                if r['id'] in data or any(r[k]!=v for k,v in c.items()) or r.get('error'):
                    raise ValueError('Failed or overlapping probe')
                if focus!='fusion' and r['group']!=focus:
                    raise ValueError('Unexpected question type')
                if focus in ('application','fusion') and any(c[k]!=old[r['id']][k] for k in c):
                    raise ValueError('Changed application question')
                data[r['id']]=r
        if len(data)!=total:
            raise ValueError('Incomplete batch series: '+name)
        return data

    trial=collect('fusion','fusion',80)
    fusion=[]
    for key in ('fixed','rrf','union'):
        arm=[r['arms'][key] for r in trial.values()]
        fusion.append([key,len(arm),sum(v['recalled'] for v in arm),sum(v['scores']['hit1'] for v in arm),
                       sum(v['scores']['hit5'] for v in arm),round(mean(v['pool_size'] for v in arm),2)])
    rows=[]
    changes=[]
    for key,title,n in [('application','原应用',100),('semantic','语义改写',50),('transfer','新场景',50)]:
        newer=collect(key,key,n)
        older=old if key=='application' else collect(key+'_base',key,n)
        for uid,r in newer.items():
            if any(r[k]!=older[uid][k] for k in ('query','gold','split')):
                raise ValueError('Unpaired result')
            if r['scores']['hit5']!=older[uid]['scores']['hit5']:
                changes.append([title,uid,'改善' if r['scores']['hit5'] else '退步',r['query'],r['gold'][0]])
        for split in ('all','dev','holdout'):
            ids=[i for i,r in newer.items() if split=='all' or r['split']==split]
            for name,group in [('原版',older),('新版',newer)]:
                part=[group[i] for i in ids]
                rows.append([title,split,name,len(part),*[pct(mean(r['scores'][k] for r in part))
                    for k in ('hit1','hit3','hit5','mrr5','ndcg5')],*latency(part)[:2]])

    # Match every returned synthetic citation to the original generator, not just the database.
    verified=count=0
    for key in ('application','semantic','transfer'):
        for p in map(Path,spec[key]):
            path=p/'data/knowledge.sqlite'
            if path.resolve()!=path or (Path(str(path)+'-wal').exists() and Path(str(path)+'-wal').stat().st_size):
                raise ValueError('Check fixture database')
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                blocks=db.execute('select path,page,body from origin join vec using(id)').fetchall()
            docs={Path(file).name+'#'+str(page):body for file,page,body in blocks}
            if len(blocks)!=100 or set(docs)!=set(targets):
                raise ValueError('Unexpected fixture pages')
            valid=set()
            for ref,(title,eq,desc,_) in targets.items():
                if ''.join(docs[ref].split())==''.join((title+'。'+desc+'。关系式'+eq).split()):
                    valid.add(ref)
            for r in map(json.loads,(p/'rows.jsonl').read_bytes().splitlines()):
                count+=len(r['ranked'])
                verified+=max(0,r['verified']-sum(ref not in valid for ref in r['ranked']))
    if any((p/'.git').exists() or (p/'knowledge.sqlite').exists() for p in out.resolve().parents):
        raise ValueError('Choose an external directory')
    out.mkdir(parents=True,exist_ok=False)
    save(out/'quality.json',dict(fusion=fusion,rows=rows,changes=changes,verified=verified,total=count,audit=audit))
    page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>检索质量对照</title>
<style>body{max-width:1250px;margin:4vw auto;padding:0 3vw;color:#153f48;background:#f4f7f8;font:15px/1.65 system-ui}
.scroll{overflow:auto}table{white-space:nowrap;background:white;width:100%;border-collapse:collapse}
td,th{padding:10px;text-align:right;border-bottom:1px solid #dae6e6}th{background:#deeeeb}
td:first-child,th:first-child{text-align:left}tr:nth-child(even){background:#eff9f5}h2{margin-top:2em}</style>
<h1>AnchorRAG · 检索质量对照</h1>
<p>每道题指定一页。前五命中等于该题的 Recall@5。新题由同一套课程卡片改写，题目不同，知识点有重合。
开发组用于比较排序方法。留出组已查看，不能当作独立盲测。时间单位为秒，含批次首次调用，不含资源等待。</p>
<h2>召回策略 · 开发组</h2>"""
    page+=table('策略 问题 候选覆盖 首位命中 前五命中 平均候选数',fusion)
    page+='<h2>实际检索 · 分组对比</h2>'+table('任务 分组 版本 题数 首位 前三 前五 MRR@5 nDCG@5 中位 P95',rows)
    page+=f'<p>文件、页码、分块和合成原文一致的引用为 {verified}/{count}。该检查验证位置与文本，不代表所有候选均回答了问题。</p>'
    page+='<h2>前五命中变化</h2>'+table('任务 编号 变化 问题 预期来源',changes)+'</html>'
    (out/'quality.html').write_text(page,encoding='utf8')


if __name__=='__main__':
    if sys.argv[1:2]==['quality']:
        quality(Path(sys.argv[2]),Path(sys.argv[3]))
    elif sys.argv[1:2]==['p0']:
        compare_p0(sys.argv[2:])
    else:
        main()
