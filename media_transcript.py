"""Collapse only verified speech overlaps; retain raw evidence and uncertainty."""
from __future__ import annotations

import json
import re

import audio_local
from dbcore import table_exists
from media_timeline import clean, clock


_RE_OVERLAP_SAFE = re.compile(r'[\u4e00-\u9fffA-Za-z ]+')
_RE_OVERLAP_GUARD = re.compile(r'不|无|非|未|除|仅|必须|禁止|如果|但是')


def _shifted_prefix(left, right):
    """Candidate ASR window that starts one character before a repeated phrase."""
    if not left.endswith('。') or not re.match(r'[\u4e00-\u9fff]{5}',right):
        return ''
    if right[0] in '不无非未勿没莫别禁仅负正零一二两三四五六七八九十百千万亿':
        return ''
    for n in range(min(12,len(left)-1,len(right)-1),3,-1):
        head=right[1:n+1]
        if left.endswith(right[:n+1]+'。'):
            return ''
        if left.endswith(head+'。') and re.fullmatch(r'[\u4e00-\u9fff]+',head):
            return head
    return ''


def _confirmed_shift(left, right, attempts):
    if not attempts or attempts=='[]':
        return ''
    head=_shifted_prefix(left,right)
    if not head:
        return ''
    try:
        evidence=json.loads(attempts)
    except (TypeError, ValueError):
        return ''
    if not isinstance(evidence,list) or len(evidence)!=1 or not isinstance(evidence[0],str):
        return ''
    def letters(text):
        return re.sub(r'[，。！？、；\s]', '', text)
    before=letters(left)[:-len(head)]
    after=letters(right[len(head)+1:])
    if len(before)<3 or len(after)<3:
        return ''
    ref=letters(evidence[0])
    span=before[-3:]+head+after[:3]
    if ref.count(span)==1 and before[-3:]+right[0]+head not in ref:
        return head
    return ''


def _common_head(text, body):
    for n in range(min(18,len(text)-1,len(body)),0,-1):
        head = body[:n]
        if not text.endswith(head+'。') or not re.fullmatch(r'[\u4e00-\u9fff]+',head):
            continue
        if n < 4:
            # A cut-off new sentence can be short. Keep the complete right-hand
            # sentence, including any negation, and require tighter timing.
            if not text.endswith('。'+head+'。') or len(body)<=n or not body[n].isalnum():
                continue
            if _RE_OVERLAP_GUARD.fullmatch(head):
                continue
        elif _RE_OVERLAP_GUARD.search(head):
            continue
        return head
    return ''


def _aligned_repeat(c, job, prior, current, shift=''):
    # Only collapse a punctuation-separated repeat when both windows independently
    # locate the same characters at the same time. Raw source rows stay intact.
    a,b,text = prior
    x,y,body = current
    if not (a < x < b < y and text.endswith('。')):
        return ''
    head = shift or _common_head(text, body)
    if not head or not table_exists(c,'word_time'):
        return ''
    n = len(head)
    def aligned(start,end,s,offset):
        row=c.execute("select sig,items from word_time where job=? and a=? and b=? and state='aligned'",
                      (job,start,end)).fetchone()
        if not row or row[0]!=audio_local.signature(s):
            return []
        try:
            items=json.loads(row[1])
            if not isinstance(items,list):
                return []
            return [(l-offset,u,v) for l,r,u,v in items if offset<=l<offset+n and r==l+1 and start<=u<v<=end]
        except (ValueError,TypeError):
            return []
    left=aligned(a,b,text,len(text)-1-n)
    right=aligned(x,y,body,int(bool(shift)))
    if len(left)!=n or len(right)!=n:
        return ''
    for i,((j,s,e),(k,t,f)) in enumerate(zip(left,right)):
        if i!=j or j!=k or max(abs(s-t),abs(e-f))>(60 if n<4 else 120) or min(e,f)<=max(s,t) or (n<4 and min(e,f)-max(s,t)<60):
            return ''
    return head


def compact(rows, *, connection=None, job=None) -> str:
    blocks = []
    prev = None
    for a, b, src, raw, txt, flag, attempts in rows:
        original = txt
        if not txt and not flag:
            continue
        if '$LANG' in txt or '<|im_' in txt:
            txt = '[无法识别]'
        joined = False
        if prev and not flag and not prev[3] and a < prev[1] and src == 'asr' and prev[2] == 'asr':
            if connection is not None and job and blocks and blocks[-1][1]==prev[1]:
                shift = _confirmed_shift(prev[5],txt,attempts)
                head = _aligned_repeat(connection,job,(prev[4],prev[1],prev[5]),(a,b,txt),shift)
                consumed = len(head) + int(bool(shift))
                if head and len(txt)>consumed and blocks[-1][3].endswith(head+'。'):
                    if len(head) < 4:
                        blocks[-1][3] = blocks[-1][3][:-len(head)-1]
                    elif b-blocks[-1][0]<=60000 and len(blocks[-1][3])+len(txt)<480:
                        blocks[-1][3] = blocks[-1][3][:-1]
                        txt = txt[consumed:]
                    else:
                        # Keep timestamps on both display blocks. A repeated
                        # prefix may be followed by the actual clause separator.
                        rest = txt[consumed:]
                        if rest.lstrip('，。'):
                            txt = rest.lstrip('，。')
                    joined = True
            if not joined:
                for i in range(min(18, len(prev[0]), len(txt)), 3, -1):
                    head = txt[:i]
                    if prev[0].endswith(head) and _RE_OVERLAP_SAFE.fullmatch(head) and not _RE_OVERLAP_GUARD.search(head):
                        txt = txt[i:]
                        break
        elif prev and a < prev[1] and src.startswith('sub:') and prev[2].startswith('sub:') and prev[0] == txt and not flag:
            continue
        prev = (clean(raw), b, src, flag, a, original)
        if not txt and not flag:
            continue
        kind = '语音' if src == 'asr' else '字幕'
        if (
            blocks and not flag and not blocks[-1][4] and blocks[-1][2] == kind
            and a - blocks[-1][1] <= 2000 and b - blocks[-1][0] <= 60000 and len(blocks[-1][3]) + len(txt) < 480
        ):
            blocks[-1][1] = max(b, blocks[-1][1])
            blocks[-1][3] += ('' if joined else ' ') + txt
        else:
            blocks.append([a, b, kind, txt, flag])
    return '\n'.join(f'{clock(a)}–{clock(b)} {kind} {text}' + (f' ⚠{flag}' if flag else '') for a, b, kind, text, flag in blocks)
