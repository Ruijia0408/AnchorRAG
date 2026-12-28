"""Scanned page and chart probes through pages3 + the local 4B inference backend."""
import argparse
import subprocess
import io
import json
import os
from pathlib import Path
import random
import re
import shutil
import time
from run import isolated, budget, save, sha
from course import topics


def render(image, path):
    import pymupdf as pdf
    if path.suffix == '.png':
        image.save(path)
    else:
        buf = io.BytesIO()
        image.save(buf, format='JPEG', quality=67)
        doc = pdf.open()
        page = doc.new_page(width=image.width, height=image.height)
        page.insert_image(page.rect, stream=buf.getvalue())
        doc.save(path)
        doc.close()


def prepare(folder, seed=98461):
    from PIL import Image, ImageDraw, ImageFont
    fonts = Path(os.environ['WINDIR'])/'Fonts'
    font = ImageFont.truetype(str(fonts/'arial.ttf'), 29)
    math_font = ImageFont.truetype(str(fonts/'cambria.ttc'), 30, index=1)
    rng = random.Random(seed)
    tasks = []
    for i in range(10):
        kind = ('bar', 'table','line','table','bar')[i%5]
        pic = Image.new('RGB',(720,440),'white')
        d = ImageDraw.Draw(pic)
        values = rng.sample(range(12,92),5)
        for j, v in enumerate(values):
            x = 100 + 128*j
            y = 355 - 3*v
            if kind == 'table':
                d.rectangle((x-64,120,x+64,285),outline='#193458',width=2)
                d.rectangle((x-63,122,x+63,200),fill='#e4eff7')
                d.text((x,160),str(j+1),font=font,fill='black',anchor='mm')
                d.text((x,241),str(v),font=font,fill='black',anchor='mm')
            else:
                d.line((44,355,675,355),fill='black',width=2)
                if kind == 'bar':
                    d.rectangle((x-36,y,x+36,354),fill='#21668a')
                else:
                    if j:
                        d.line((x-128,355-3*values[j-1],x,y),width=3,fill='#337a9b')
                    d.ellipse((x-6,y-6,x+6,y+6),fill='#222e6d')
                d.text((x,390),str(j+1),font=font,fill='black',anchor='mm')
                d.text((x,y-26),str(v),font=font,fill='black',anchor='mm')
        gold = [values[0], values[2], values[4], values.index(max(values))+1, abs(values[1]-values[3])]
        prompt = ('第一行或横轴是编号，另一行或数据点标签是数值。依次给出编号1、3、5的数值，最大值对应的编号，编号2与4数值差的绝对值。'
                  '只输出五个整数，英文逗号分隔。')
        f = folder / (f'plot{i}'+('.png' if i%2 else '.pdf'))
        render(pic, f)
        tasks.append(dict(file=f.name, group=kind, gold=gold, prompt=prompt, split='holdout' if i in (3,9) else 'dev'))
    for i in range(10):
        pic = Image.new('RGB',(660,600),'white')
        d = ImageDraw.Draw(pic)
        gold = [a[1] for a in topics()[i*10:i*10+10]]
        for j, eq in enumerate(gold):
            if d.textlength(eq, font=math_font)>625:
                raise ValueError('formula cropped')
            d.text((25,10+58*j),eq,font=math_font,fill='black')
        f = folder / (f'formula{i}'+('.png' if i%2 else '.pdf'))
        render(pic,f)
        tasks.append(dict(file=f.name,group='scan',gold=gold,
                          prompt='逐行原样转录图中的十个公式，保留大小写、上下标和符号。输出纯文本，每行一个公式，不编号，不要解释，不用LaTeX。',
                          split='holdout' if i in (3,9) else 'dev'))
    return tasks


def norm(x):
    return re.sub(r'\s+', '', x).replace('−','-').replace('∣','|').replace('^2','²').replace('^3','³')


def notation(text):
    """Narrow notation comparison only. Never replace the original or infer missing indices."""
    symbols = {'alpha':'α','beta':'β','gamma':'γ','delta':'δ','Delta':'Δ','Sigma':'Σ','theta':'θ',
               'lambda':'λ','mu':'μ','pi':'π','rho':'ρ','sigma':'σ','tau':'τ','omega':'ω','eta':'η',
               'phi':'φ','Phi':'Φ','cup':'∪','cos':'cos','sin':'sin','ln':'ln','sqrt':'√'}
    value = re.sub(r'\\([A-Za-z]+)',lambda m:symbols.get(m[1],m[0]),text)
    value = re.sub(r'([√^])\{([A-Za-z0-9α-ω]|\([^{}]+\))\}',r'\1\2',value)
    value = re.sub(r'\^([23])(?![0-9.])',lambda m:'²' if m[1]=='2' else '³',value)
    return re.sub(r'\s+', '', value).replace('−','-').replace('∣','|')


def audit_formulas(folder, destination):
    from html import escape
    from report import load_run
    rows,meta = load_run(folder,'vision')
    if any((p/'.git').exists() or (p/'knowledge.sqlite').exists() for p in destination.resolve().parents):
        raise ValueError('Choose an external directory')
    results=[]
    for row in rows:
        if row['group']!='scan':
            continue
        try:
            values=json.loads(row['output'])['values']
            if not isinstance(values,list) or len(values)!=len(row['gold']):
                raise ValueError
        except (ValueError,TypeError,KeyError):
            values=[None]*len(row['gold'])
        for i,(gold,actual,strict) in enumerate(zip(row['gold'],values,row['correct']),1):
            same=isinstance(actual,str) and notation(gold)==notation(actual)
            label='原规则通过' if strict else '仅记法差异' if same else '需核图'
            results.append([row['file'],i,gold,actual,label])
    if len(results)!=100:
        raise ValueError('Expected 100 formula records')
    counts={k:sum(r[-1]==k for r in results) for k in ['原规则通过','仅记法差异','需核图']}
    destination.mkdir(parents=True,exist_ok=False)
    save(destination/'audit.json',dict(sha=sha(folder/'rows.jsonl'),model=meta['model'],counts=counts,rows=results))
    from report import table
    body="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>公式核验</title><style>body{font:16px/1.6 system-ui;color:#153f48;background:#f2f6f7;max-width:1100px;padding:3vw;margin:auto}
td,th{padding:8px;text-align:left;white-space:nowrap;border-bottom:1px solid #dae7ec}th{background:#d9ece8}
table{background:white;width:100%;border-collapse:collapse}.scroll{overflow:auto}td:nth-child(3),td:nth-child(4){font-family:monospace}</style>
<h1>公式转录 · 原始输出核验</h1><p>使用既有输出，不重新推理。保留原判分，只对差异项额外检查部分符号、函数名和括号。记法一致不证明代数等价。下标、未知命令和结构差异保留待核。样本为十页合成图像。</p>"""
    for label in ('需核图','仅记法差异','原规则通过'):
        body+=f'<h2>{escape(label)} · {counts[label]}</h2>'+table('文件 行 预设原式 模型输出',
                    [r[:4] for r in results if r[-1]==label])
    (destination/'audit.html').write_text(body+'</html>',encoding='utf8')


def gpu_check(first=False):
    text = subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,utilization.gpu,memory.free',
                                    '--format=csv,noheader,nounits'],text=True,timeout=6)
    temp, load, free = map(int,text.splitlines()[0].split(','))
    if temp >= 76 or (first and (load>20 or free<6500)):
        raise RuntimeError('GPU busy or hot')
    return temp


def measured_chart(c, model):
    import anchor_qa
    import rag
    result = dict(check_page=dict(file=c['file'],page=1,source_id='S1'), warnings=[])
    anchor_qa.inspect_page(c['prompt'],result,model,rag)
    chart=result.get('vision',{}).get('chart',{})
    readings=dict(zip(chart.get('labels',[]),chart.get('values',[])))
    best=chart.get('max_ids',[])
    delta=chart.get('differences',[])
    got=[readings.get(i) for i in (1,3,5)]+[best[0] if len(best)==1 else None,
                                           delta[0][2] if delta else None]
    return json.dumps(dict(values=got,chart=chart,warnings=result['warnings']),ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--gpu',action='store_true')
    parser.add_argument('--extract',action='store_true',help='Diagnostic only: read values then calculate locally')
    parser.add_argument('--chart',action='store_true',help='Run the actual single-series inspection path')
    parser.add_argument('--fresh',action='store_true')
    args = parser.parse_args()
    if args.chart and args.extract:
        parser.error('Choose one protocol')
    out,db = isolated('vision')
    import psutil
    if psutil.virtual_memory().available < 8*1024**3:
        raise RuntimeError('Not enough free memory')
    import pages3
    from localvision import Batch
    eng = Path(os.environ['BENCH_ENGINE']).resolve(strict=True)
    db.ENGINE.mkdir()
    for f in [eng/'llama-server.exe',*eng.glob('*.dll')]:
        shutil.copyfile(f, db.ENGINE / f.name)
    tasks = prepare(db.DOCS, 601371 if args.fresh else 98461)
    if args.extract or args.chart or args.fresh:
        tasks = [c for c in tasks if c['group']!='scan']
    save(out/'cases.json', tasks)
    if args.gpu:
        from localvision import vision_device
        gpu_check(True)
        if not vision_device():
            raise RuntimeError('No Vulkan adapter')
    save(out/'meta.json',dict(cpu=not args.gpu,fresh=args.fresh,protocol='chart' if args.chart else 'extract' if args.extract else 'structured',model='4B',files={p.name:sha(p) for p in (db.MODELS/'Qwen3.5-4B').glob('*.gguf')}))
    with Batch(model='4B',cpu=not args.gpu) as model, (out/'rows.jsonl').open('x',encoding='utf8') as log:
        for c in tasks:
            budget()
            img = pages3.display(db.DOCS/c['file'],1,800)
            t = time.perf_counter()
            if args.gpu:
                gpu_check()
            scan = c['group']=='scan'
            length = len(c['gold'])
            schema = dict(type='object', required=['values'], additionalProperties=False,
                          properties={'values':dict(type='array',minItems=length,maxItems=length,
                                                    items={'type':'string' if scan else 'integer'})})
            prompt = c['prompt'].split('只输出')[0].split('输出纯文本')[0] + '按顺序填写 JSON 的 values 数组。'
            if args.extract:
                prompt = '按从左到右的顺序，抄录编号1、2、3、4、5对应的五个数据值。不要输出编号。填写JSON的values。'
            if args.chart:
                import anchor_qa
                prompt = anchor_qa.CHART_PROMPT
                text = measured_chart(c, model)
            else:
                text = model.qwen(img,{'prompt':prompt,'limit':900 if scan else 500,'schema':schema})
            if text is None:
                print('inference error',model.errors,flush=True)
                model.failed.discard('qwen')
            raw = text or ''
            try:
                got = json.loads(raw)['values']
                if not isinstance(got,list) or len(got)!=length:
                    raise ValueError
            except (ValueError,TypeError,KeyError):
                got = [None]*length
            if args.extract and all(type(x) is int for x in got):
                got = [got[0],got[2],got[4],got.index(max(got))+1,abs(got[1]-got[3])]
            correct = [(isinstance(x,str) and norm(x)==norm(y)) if scan else x==y
                       for x,y in zip(got,c['gold'])]
            rss = psutil.Process(model.llm.pid).memory_info().peak_wset if model.llm else None
            row = dict(**c, correct=correct, output=raw, seconds=time.perf_counter()-t, peak=rss,error=None in got,device=model.device,prompt_used=prompt)
            log.write(json.dumps(row,ensure_ascii=False)+'\n')
            log.flush()
            print(c['file'],sum(correct),round(row['seconds'],1),flush=True)
            time.sleep(2)
            if not model.llm and not text:
                raise RuntimeError('Model unavailable')
    save(out/'complete.json',dict(rows=len(tasks),sha=sha(out/'rows.jsonl')))


if __name__ == '__main__':
    import sys
    if sys.argv[1:2]==['audit']:
        audit_formulas(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        main()
