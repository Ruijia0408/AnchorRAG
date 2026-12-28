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


def plate(kind, nums):
    from PIL import Image, ImageDraw, ImageFont
    def font(size):
        return ImageFont.truetype(str(Path(os.environ['WINDIR'])/'Fonts/cambria.ttc'),size,index=1)
    image=Image.new('RGB',(2000,1600),'white')
    d=ImageDraw.Draw(image)
    for j in range(14):
        d.text((110,100+85*j),f'Example {j+1}      F(x) = {j+2}x + {2*j+1}       t = {j+3} s',font=font(28),fill='#374652')
    d.rectangle((1100,850,1580,1220),outline='#175380',width=4)
    d.text((1120,865),'B',font=font(28),fill='#175380')
    a,b,c,e=nums
    def label(x,y,text,size=26):
        d.text((x,y),str(text),font=font(size),fill='black',anchor='mm')
    if kind=='math':
        label(1200,1030,'x',48)
        label(1225,1050,a,22)
        label(1225,1010,b,22)
        label(1270,1030,'+',36)
        label(1340,1002,c,32)
        d.line((1295,1030,1385,1030),fill='black',width=3)
        label(1335,1059,'√',40)
        label(1356,1059,e,30)
        d.line((1333,1041,1370,1041),fill='black',width=2)
        prompt='依次给出 x 的下标、上标、分子、分母根号内的数字。'
    elif kind=='matrix':
        for x,sign in [(1230,1),(1430,-1)]:
            d.line([(x+12*sign,950),(x,950),(x,1110),(x+12*sign,1110)],fill='black',width=3)
        for j,v in enumerate(nums):
            label(1280+j%2*100,990+j//2*80,v,32)
        prompt='把矩阵先从左到右，再从上到下逐行抄录。'
    elif kind=='circuit':
        d.line([(1160,1010),(1490,1010),(1490,1130),(1160,1130),(1160,1010)],fill='black',width=3)
        for j,v in enumerate(nums):
            x,y=[(1250,1010),(1400,1010),(1250,1130),(1400,1130)][j]
            d.rectangle((x-45,y-16,x+45,y+16),fill='white',outline='black',width=2)
            label(x,y,str(v)+'Ω',23)
        prompt='先上支路、再下支路，各自从左到右读电阻阻值，省略单位。'
    elif kind=='graph':
        d.line([(1150,935),(1150,1150),(1510,1150)],fill='black',width=2)
        points=[(1200+90*j,1140-20*v) for j,v in enumerate(nums)]
        d.line(points,fill='#1260a0',width=3)
        for (x,y),v in zip(points,nums):
            d.ellipse((x-5,y-5,x+5,y+5),fill='black')
            label(x,y-23,v)
        prompt='由左到右读折线各顶点标出的纵坐标。'
    else:
        d.line([(1210,1120),(1210,975),(1340,975),(1340,1040),(1450,1040),(1450,1120),(1210,1120)],fill='black',width=3)
        for xy,v in zip([(1170,1048),(1275,944),(1490,1080),(1330,1155)],nums):
            label(*xy,v)
        prompt='阶梯零件按左侧高度、顶部水平段、右侧高度、底边全长的顺序读标注尺寸。'
    return image,prompt


def panels():
    """Score extraction, arithmetic, provenance and caution independently."""
    import hashlib
    from PIL import Image, ImageDraw, ImageFont
    out,db=isolated('panels')
    import rag, anchor_qa
    from localvision import Batch, vision_device
    gpu_check(True)
    engine=Path(os.environ['BENCH_ENGINE']).resolve(strict=True)
    db.ENGINE.mkdir()
    for f in [engine/'llama-server.exe',*engine.glob('*.dll')]:
        shutil.copyfile(f,db.ENGINE/f.name)
    if not vision_device():
        raise RuntimeError('Vulkan unavailable')
    labels=[10,20,40,70,90]
    font=ImageFont.truetype('arial.ttf',30)
    q='图表中编号10与40的差值，最大值与最小值对应的编号？'
    cases=[[12,24,7,24,13],[-6,11,17,5,-6],[12.5,6.5,15,10,22.5],[19,4,4,23,16]]
    with Batch(model='4B',cpu=False) as batch,(out/'rows.jsonl').open('x',encoding='utf8') as log:
        for i,gold in enumerate(cases):
            budget()
            temp=gpu_check()
            im=Image.new('RGB',(960,550),'white')
            draw=ImageDraw.Draw(im)
            draw.line((40,340,920,340),'gray',2)
            points=[(120+175*j,340-11*v) for j,v in enumerate(gold)]
            if i%2:
                draw.line(points,'navy',4)
            for (x,y),label,v in zip(points,labels,gold):
                if i%2:
                    draw.ellipse((x-6,y-6,x+6,y+6),'navy')
                else:
                    draw.rectangle((x-40,min(y,340),x+40,max(y,340)),'steelblue')
                draw.text((x,y-24 if v>0 else y+24),str(v),'black',font,anchor='mm')
                draw.text((x,497),str(label),'black',font,anchor='mm')
            name=f'panel{i}.png'
            im.save(db.DOCS/name)
            page=dict(file=name,page=1,source_id='S1')
            result=dict(check_page=page,warnings=[],hits=[dict(**page,text='chart')])
            anchor_qa.inspect_page(q,result,batch,rag)
            if batch.cpu:
                raise RuntimeError('GPU fallback')
            v=result.get('vision',{})
            c=v.get('chart',{})
            observed=dict(zip(c.get('labels',[]),c.get('values',[])))
            digest=hashlib.sha256(rag.lib.display(db.DOCS/name,1,1800)).hexdigest()
            def ids(op):
                return [k for k,x in zip(labels,gold) if x==op(gold)]
            row=dict(file=name,temp=temp,labels=labels,gold=gold,result=result,
                     reads=sum(observed.get(k)==x for k,x in zip(labels,gold)),
                     extrema=c.get('max_ids')==ids(max) and c.get('min_ids')==ids(min),
                     delta=c.get('differences')==[[10,40,abs(gold[0]-gold[2])]],
                     source=all(v.get(k)==x for k,x in page.items()) and v.get('sha256')==digest,
                     caution=v.get('verification')=='machine_only')
            log.write(json.dumps(row)+'\n')
            log.flush()
            print(name,row['reads'],row['extrema'],row['delta'],row['source'],row['caution'],flush=True)
            time.sleep(2)
    save(out/'complete.json',dict(rows=len(cases),sha=sha(out/'rows.jsonl')))


def detail_test():
    import sys
    spatial='--spatial' in sys.argv[4:]
    named='--named' in sys.argv[4:]
    if named and spatial:
        raise ValueError('Choose one comparison')
    count=int(sys.argv[2])
    start=int(sys.argv[3])
    if not (1<=count<=4 and 0<=start<=(8 if named else 4)-count):
        raise ValueError('Invalid range')
    out,db=isolated('named' if named else 'spatial' if spatial else 'detail')
    import rag
    from localvision import Batch, vision_device
    gpu_check(True)
    engine=Path(os.environ['BENCH_ENGINE']).resolve(strict=True)
    db.ENGINE.mkdir()
    for f in [engine/'llama-server.exe',*engine.glob('*.dll')]:
        shutil.copyfile(f,db.ENGINE/f.name)
    if not vision_device():
        raise RuntimeError('Vulkan unavailable')
    save(out/'meta.json',dict(start=start,count=count,model='4B',device='Vulkan',spatial=spatial,named=named))
    with Batch(model='4B',cpu=False) as batch,(out/'rows.jsonl').open('x',encoding='utf8') as log:
        for i in range(start,start+count):
            rng=random.Random(28041+i)
            for kind in ('math','matrix','circuit','graph','drawing'):
                if (spatial or named) and kind!='math':
                    continue
                gold=rng.sample(range(2,10),4)
                if kind=='drawing':
                    gold=sorted(gold)
                    gold=[gold[2],gold[1],gold[0],gold[3]]
                im,question=plate(kind,gold)
                name=f'{kind}{i}.png'
                im.save(db.DOCS/name)
                row=dict(file=name,group=kind,gold=gold)
                if spatial:
                    question='按图形位置抄录，第一项是 x 右上角的数字，第二项是 x 右下角的数字，第三项是分数线上方的数字，第四项是根号内的数字。'
                arms=('page','detail') if i%2==0 else ('detail','page')
                if named:
                    arms=('named',) if i<4 else ('detail','named') if i%2==0 else ('named','detail')
                for arm in (('detail',) if spatial else arms):
                    budget()
                    gpu_check()
                    region=None if arm=='page' else [.54,.52,.80,.78]
                    data=rag.original_image(name,1,region=region).data
                    t=time.perf_counter()
                    schema=dict(type='object',required=['values'],additionalProperties=False,
                                properties=dict(values=dict(type='array',minItems=4,maxItems=4,items=dict(type='integer'))))
                    prompt='只看标为B的方框。'+question+'将四个数字填入values。'
                    if arm=='named':
                        keys=['superscript','subscript','numerator','radicand']
                        schema=dict(type='object',required=keys,additionalProperties=False,
                                    properties={key:dict(type='integer') for key in keys})
                        prompt='只看标为B的方框。抄录 x 右上方的上标 superscript、右下方的下标 subscript、分子 numerator 和根号内的数 radicand。'
                    raw=batch.qwen(data,dict(prompt=prompt,schema=schema,limit=150))
                    if not raw or batch.cpu:
                        raise RuntimeError('Inference unavailable or GPU fallback')
                    try:
                        answer=json.loads(raw)
                        got=([answer[keys[j]] for j in (1,0,2,3)] if arm=='named' else answer['values'])
                        if not isinstance(got,list) or len(got)!=4: raise ValueError
                    except (ValueError,TypeError,KeyError):
                        got=[None]*4
                    if spatial:
                        row['raw_positions']=got
                        got=[got[1],got[0],*got[2:]]
                    row[arm]=dict(got=got,correct=sum(x==y for x,y in zip(gold,got)),seconds=time.perf_counter()-t)
                    time.sleep(1.5)
                log.write(json.dumps(row)+'\n')
                log.flush()
                print(name,{a:row[a]['correct'] for a in ('page','detail','named') if a in row},flush=True)
    save(out/'complete.json',dict(rows=count if spatial or named else count*5,sha=sha(out/'rows.jsonl')))


if __name__ == '__main__':
    import sys
    if sys.argv[1:2]==['detail']:
        detail_test()
    elif sys.argv[1:2]==['panels']:
        panels()
    elif sys.argv[1:2]==['audit']:
        audit_formulas(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        main()
