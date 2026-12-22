"""Persistent CPU ASR process. Receives mono f32 PCM via stdin, never opens a user file."""
import sys,json,struct,re
from pathlib import Path
import numpy as np
import sherpa_onnx
root=Path(__file__).resolve().parent
cfg_path=root/'Background/asr.json'
cfg=json.loads(cfg_path.read_bytes()) if cfg_path.is_file() else {'model':'0.6B','threads':4}
rec=None
def decode(x):
    global rec
    if rec is None:
        p=next((root/'models').glob('sherpa-onnx-qwen3-asr-'+cfg['model']+'-int8*'))
        rec=sherpa_onnx.OfflineRecognizer.from_qwen3_asr(conv_frontend=str(p/'conv_frontend.onnx'),encoder=str(p/'encoder.int8.onnx'),decoder=str(p/'decoder.int8.onnx'),tokenizer=str(p/'tokenizer'),num_threads=cfg['threads'],provider='cpu',max_total_len=512,max_new_tokens=220)
    stream=rec.create_stream()
    stream.accept_waveform(16000,x)
    rec.decode_stream(stream)
    return stream.result.text
def failure(text):
    if not text.strip() or '$LANG' in text or '<|im_' in text:return '空白或异常标记'
    if re.search(r'(.{2,28})\1{4,}',text) or len(text)>215:return '重复或疑似截断'
    return ''
def transcribe(raw):
    x=np.frombuffer(raw,dtype='<f4')
    if not len(x):return ['','','音轨无数据',[]]
    if np.max(np.abs(x))<0.0001:return ['','','',[]]
    text=decode(x)
    flag=failure(text)
    if flag and len(x)>64000:
        mid=len(x)//2
        halves=[decode(x[:mid]),decode(x[mid:])]
        if not any(map(failure,halves)):return [text,' '.join(halves),'分段重试，请留意衔接',halves]
        return [text,text,flag,halves]
    return [text,text,flag,[]]
while header:=sys.stdin.buffer.read(4):
    n=struct.unpack('<I',header)[0]
    if n>16000*4*26:raise ValueError('PCM length')
    raw=sys.stdin.buffer.read(n)
    if len(raw)!=n:break
    print(json.dumps(transcribe(raw)),flush=True)

