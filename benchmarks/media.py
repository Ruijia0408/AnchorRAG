"""Local Windows TTS, model-supplied reference recordings, timestamp and frame probes."""
import io
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from pathlib import Path
from run import budget, isolated, save, sha
from course import topics


def cleaned(s):
    return ''.join(x for x in unicodedata.normalize('NFKC',s).lower() if x.isalnum())


def distance(a, b):
    row = list(range(len(b)+1))
    for i, x in enumerate(a, 1):
        old, row = row, [i]
        for j,y in enumerate(b,1):
            row.append(min(old[j]+1,row[-1]+1,old[j-1]+(x!=y)))
    return row[-1]


def audio(folder, model, samples=None):
    import win32com.client as com
    voice = com.Dispatch('SAPI.SpVoice')
    voice.Voice = next(v for v in voice.GetVoices() if 'Huihui' in v.GetDescription())
    tasks = []
    for i in range(25 if samples is None else len(samples)):
        sentence = topics()[i*4][2] if samples is None else samples[i]
        path = folder / f'speech{i:02}.wav'
        stream = com.Dispatch('SAPI.SpFileStream')
        stream.Format.Type = 18
        stream.Open(str(path),3,False)
        try:
            voice.AudioOutputStream = stream
            voice.Rate = (0,2,4,1,3)[i%5]
            voice.Speak(sentence,0)
        finally:
            stream.Close()
        tasks.append((path,sentence,'tts'))
    if samples is not None:
        return tasks
    tests = model/'test_wavs'
    if (tests/'transcript.txt').is_file():
        for line in (tests/'transcript.txt').read_text('utf-8-sig').splitlines():
            if not line.strip():
                continue
            name, label = line.split(maxsplit=1)
            if name in {'fast1.wav','codeswitch.wav','noise1-en.wav','cantonese.wav'} and (tests/name).is_file():
                shutil.copyfile(tests/name,folder/name)
                tasks.append((folder/name,label,'reference'))
    return tasks


def timecode(ms):
    return f'00:00:{ms//1000:02},{ms%1000:03}'


def video(folder):
    import media_v1
    from PIL import Image,ImageDraw
    path = folder / 'clock.mp4'
    # Each of 250 video frames carries its own eight-bit frame number.
    cmd = [media_v1.exe('ffmpeg'),'-loglevel','error','-f','rawvideo','-pixel_format','rgb24',
           '-video_size','320x120','-framerate','10','-i','pipe:0','-threads','1','-c:v','mpeg4',
           '-g','10','-pix_fmt','yuv420p',str(path)]
    frames = bytearray()
    for n in range(250):
        im = Image.new('RGB',(320,120),'black')
        draw = ImageDraw.Draw(im)
        for bit in range(8):
            if n & (1<<bit):
                draw.rectangle((bit*40,0,bit*40+39,119),fill='white')
        frames.extend(im.tobytes())
    subprocess.run(cmd,input=frames,check=True,timeout=45)
    lines = []
    for i in range(25):
        a = 1000*i+100
        lines.append(f'{i+1}\n{timecode(a)} --> {timecode(a+700)}\nMARK{i:02}\n\n')
    path.with_suffix('.srt').write_text(''.join(lines),encoding='utf8')
    return path


def main():
    out, db = isolated('media')
    if os.environ.get('BENCH_ASR'):
        os.environ['LOCALRAG_ASR_PYTHON'] = str(Path(os.environ['BENCH_ASR']).resolve(strict=True))
    save(db.BACKGROUND/'asr-runtime.json',dict(provider='cpu',threads=2))
    save(db.BACKGROUND/'asr.json',dict(model='0.6B',threads=2))
    import catalog, media_v1, rag, speech
    from PIL import Image
    library = db.DOCS/'Eval'
    library.mkdir()
    model = next(db.MODELS.glob('sherpa-onnx-qwen3-asr-0.6B-int8*'))
    tasks = audio(library,model)
    movie = video(library)
    save(out/'cases.json',[{'file':p.name,'group':g,'reference_hash':sha(p)} for p,t,g in tasks])
    measure(out, tasks, movie, model)


def measure(out, tasks, movie, model):
    import catalog, media_v1, rag, speech
    from PIL import Image
    def pace(path, *args):
        budget()
    budget()
    with catalog.connection() as c:
        media_v1.refresh(c)
        t = time.perf_counter()
        warnings, _ = speech.transcribe_batch(c, gate=pace)
        wall = time.perf_counter()-t
        meta = dict(warnings=warnings, seconds=wall,model=model.name,files=len(tasks),
                    states=[list(r) for r in c.execute('select state,count(*) from media_slot group by state')])
        save(out/'meta.json',meta)
    rows = []
    for i,(p, text, group) in enumerate(tasks):
        res = speech.read_media('Eval/'+p.name,raw=True,visual=False)
        actual = ''.join(r['text'] for r in res.get('segments',[]) if r['source']=='asr')
        ref, hyp = cleaned(text), cleaned(actual)
        row = dict(group=group,file=p.name, chars=len(ref), errors=distance(ref,hyp),
                   state=res.get('state'),empty=not hyp,split='holdout' if i%5==0 else 'dev')
        if group=='tts':
            row.update(reference=text,hypothesis=actual)
        rows.append(row)
    for i in range(25):
        budget()
        t = 1000*i + (i%7+1)*100
        image = rag.video_frame('Eval/'+movie.name,t)
        im = Image.open(io.BytesIO(image.data)).convert('L')
        frame = sum(1<<bit for bit in range(8) if im.getpixel((20+bit*40,60))>128)
        segments = speech.read_media('Eval/'+movie.name,start_ms=t,end_ms=t+1,raw=True,visual=False)
        seg = next((s for s in segments.get('segments',[]) if s['text']==f'MARK{i:02}'),None)
        rows.append(dict(group='video',time=t,actual_ms=frame*100,offset=abs(frame*100-t),
                         subtitle=bool(seg and seg['start_ms']==i*1000+100 and seg['end_ms']==i*1000+800),
                         split='holdout' if i%5==0 else 'dev'))
    with (out/'rows.jsonl').open('x',encoding='utf8') as log:
        for row in rows:
            log.write(json.dumps(row,ensure_ascii=False)+'\n')
    save(out/'complete.json',dict(rows=len(rows),sha=sha(out/'rows.jsonl')))
    print(meta['states'],len(rows),round(wall,1),flush=True)


def mixed(count):
    """Isolated speech and timestamp checks. Keep the raw alignment for paired replay."""
    examples=[
        '电压为负三点五毫伏，请检查电流方向。',
        '使用 Python 读取 CSV 文件，然后计算平均值。',
        '先检查 CPU 温度，再观察 GPU 的使用率。',
        '电路中有两个电阻，分别是十欧姆和二十欧姆。',
        '在 Excel 里面输入数据，然后导出 PDF 文件。',
        '采样频率为四十八千赫兹，信噪比是二十分贝。',
    ]
    if count not in (2,4):
        raise ValueError('Use a pilot of two or a separate batch of four')
    out,db=isolated('mixed')
    if os.environ.get('BENCH_ASR'):
        os.environ['LOCALRAG_ASR_PYTHON']=str(Path(os.environ['BENCH_ASR']).resolve(strict=True))
    save(db.BACKGROUND/'asr-runtime.json',dict(provider='cpu',threads=2))
    save(db.BACKGROUND/'asr.json',dict(model='0.6B',threads=2))
    import catalog,media_v1,speech,audio_local
    folder=db.DOCS/'Eval'
    folder.mkdir()
    tasks=audio(folder,None,examples[:2] if count==2 else examples[2:])
    budget()
    with catalog.connection() as c:
        media_v1.refresh(c)
        start=time.perf_counter()
        warnings=speech.batch(c,gate=lambda *args:budget())
        save(out/'meta.json',dict(warnings=warnings,seconds=time.perf_counter()-start))
        rows=[]
        for path,text,_ in tasks:
            parts=[]
            for a,b,clean,sig,items in c.execute("""
                select s.a,s.b,s.clean,w.sig,w.items from speech_link l
                join speech_part s using(job) left join word_time w using(job,a,b)
                where l.path=? and s.src='asr' order by s.a""",(str(path),)):
                entry=(sig,json.loads(items)) if items else None
                parts.append(dict(a=a,b=b,text=clean,entry=entry,phrases=audio_local.phrases(clean,a,b,entry)))
            hypothesis=''.join(p['text'] for p in parts)
            rows.append(dict(file=path.name,reference=text,hypothesis=hypothesis,parts=parts,
                             errors=distance(cleaned(text),cleaned(hypothesis)),chars=len(cleaned(text))))
            print(path.name,hypothesis,len(parts),flush=True)
        save(out/'mixed.json',rows)
        if warnings or not all(r['parts'] and all(p['entry'] and p['entry'][1] for p in r['parts']) for r in rows):
            raise RuntimeError('Incomplete transcription, see meta.json')
        save(out/'complete.json',dict(rows=count,sha=sha(out/'mixed.json')))


if __name__=='__main__':
    import sys
    if sys.argv[1:2]==['mixed']:
        mixed(int(sys.argv[2]))
    else:
        main()
