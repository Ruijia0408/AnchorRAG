"""Local FFmpeg and FFprobe adapters. All external times are milliseconds."""
from __future__ import annotations

import functools
import json
import math
from pathlib import Path
import shutil
import subprocess


FORMATS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mp3,wav,flac,aac,ogg,asf,mpegts'


@functools.cache
def exe(name: str) -> str:
    from dbcore import ENGINE
    local = ENGINE / f'{name}.exe'
    found = str(local) if local.is_file() else (shutil.which(name) or str(Path('C:/msys64/ucrt64/bin') / f'{name}.exe'))
    if not Path(found).is_file():
        raise ValueError(f'缺少 {name}（请安装 FFmpeg 或将 {name}.exe 放入 engine/ 目录）')
    return found


def probe(path: Path) -> dict:
    try:
        res = subprocess.run(
            [
                exe('ffprobe'), '-v', 'error',
                '-protocol_whitelist', 'file,pipe',
                '-format_whitelist', FORMATS,
                '-show_entries', 'format=format_name,duration:format_tags=title:stream=index,codec_name,codec_type,width,height,sample_rate,channels,duration:stream_tags=language:stream_disposition=attached_pic',
                '-of', 'json', str(path.resolve()),
            ],
            capture_output=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=True,
        )
        obj = json.loads(res.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise ValueError('媒体无法读取，请检查格式、文件完整性和 FFprobe') from exc

    fmt = obj.get('format', {})
    streams = [s for s in obj.get('streams', []) if not s.get('disposition', {}).get('attached_pic')]
    v = [s for s in streams if s.get('codec_type') == 'video']
    a = [s for s in streams if s.get('codec_type') == 'audio']
    subs = [s for s in streams if s.get('codec_type') == 'subtitle']
    if not (v or a):
        raise ValueError('无可用音视频轨道')
    length = max(
        (float(x.get('duration', 0)) for x in [fmt, *streams] if str(x.get('duration', '')).replace('.', '', 1).isdigit()),
        default=0.0,
    )
    return {
        'kind': '视频' if v else '音频',
        'seconds': length if math.isfinite(length) and length > 0 else None,
        'title': fmt.get('tags', {}).get('title', '')[:180],
        'container': fmt.get('format_name'),
        'video': v,
        'audio': a,
        'subtitles': subs,
    }


def run(args: list[str], timeout: int = 120) -> bytes:
    return subprocess.run(
        [exe('ffmpeg'), '-v', 'error', '-nostdin', '-protocol_whitelist', 'file,pipe', *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout


def pcm(p: Path, idx: int, a: int, b: int, *, run=run) -> bytes:
    # Seeking exactly at a video boundary can skip up to a GOP of audio.
    # Decode a short preroll, restore the PTS origin, then cut on the output clock.
    seek = max(0, a - 2000)
    return run([
        '-ss', str(seek / 1000), '-format_whitelist', FORMATS,
        '-i', str(p), '-map', f'0:{idx}', '-ss', str((a - seek) / 1000),
        '-t', str((b - a) / 1000), '-vn', '-af', 'aresample=16000:async=1:first_pts=0',
        '-ar', '16000', '-ac', '1', '-f', 'f32le', 'pipe:1',
    ])


def samples(p: Path, idx: int, start: int, end: int):
    import numpy as np

    raw = run([
        '-ss', str(start / 1000), '-format_whitelist', FORMATS,
        '-i', str(p), '-map', f'0:{idx}', '-t', str((end - start) / 1000),
        '-an', '-vf', 'fps=4:start_time=0:round=up,scale=512:288:flags=area',
        '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
    ])
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 288, 512, 3)


def displayed_frame(p: Path, idx: int, t: int) -> bytes:
    """Decode the frame visible at t, including the hold before the next PTS."""
    # Keep preroll from the previous keyframe. Relative timestamps at or before
    # zero are eligible for output tick zero; positive PTS round to a later tick.
    data = run([
        '-ss', str(t / 1000), '-noaccurate_seek', '-threads', '1',
        '-format_whitelist', FORMATS, '-i', str(p), '-map', f'0:{idx}',
        '-vf', 'fps=fps=1:start_time=0:round=up:eof_action=pass',
        '-frames:v', '1', '-an', '-vcodec', 'png', '-threads', '1',
        '-f', 'image2pipe', 'pipe:1',
    ])
    if not data.startswith(b'\x89PNG'):
        raise ValueError('未解出该时刻的画面，请核对视频时长')
    return data


def seek_frame(p: Path, idx: int, t: int) -> bytes:
    data = run([
        '-ss', str(t / 1000), '-format_whitelist', FORMATS,
        '-i', str(p), '-map', f'0:{idx}', '-frames:v', '1',
        '-an', '-vcodec', 'png', '-f', 'image2pipe', 'pipe:1',
    ])
    if not data.startswith(b'\x89PNG'):
        raise ValueError('未解出完整画面')
    return data
