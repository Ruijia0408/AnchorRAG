"""Online video URL probe and local download into Documents/ via yt-dlp + FFmpeg."""
from pathlib import Path
import ipaddress, re, tempfile, urllib.parse
import catalog, media_v1, source

QUALITIES = {
    '720p': 'bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]/best',
    '1080p': 'bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best',
    'audio': 'bestaudio[ext=m4a]/bestaudio/best',
}

def check_url(url: str) -> str:
    u = (url or '').strip()
    if not u or len(u) > 2048:
        raise ValueError('请输入有效的视频网址')
    p = urllib.parse.urlparse(u)
    if p.scheme.lower() not in ('http', 'https') or not p.hostname:
        raise ValueError('仅支持 http:// 或 https:// 网址')
    host = p.hostname.lower()
    if host in ('localhost',) or host.endswith('.local'):
        raise ValueError('不允许访问本机或局域网地址')
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError('不允许访问本机或内网 IP')
    except ValueError as exc:
        if '不允许' in str(exc):
            raise
    return u

def clean_name(name: str, fallback: str = 'video') -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', ' ', (name or '').strip())
    s = re.sub(r'\s+', ' ', s).strip(' .')
    if not s or catalog.reserved(s):
        s = fallback
    return s[:100].rstrip(' .') or fallback

def resolve_target(shelf: str, subfolder: str = '') -> Path:
    base = source.docs.resolve()
    key = (shelf or '').strip()
    if key == catalog.INBOX:
        dest = catalog.safe(source.docs / catalog.INBOX)
    else:
        dest = catalog.shelf(key)
    sub = (subfolder or '').strip().replace('\\', '/')
    if sub:
        parts = [clean_name(x, '') for x in sub.split('/') if x.strip()]
        parts = [x for x in parts if x and x not in ('.', '..')]
        if len(parts) > 6:
            raise ValueError('子目录层级过深')
        for part in parts:
            dest = dest / part
        dest = catalog.safe(dest)
    if not dest.resolve().is_relative_to(base):
        raise ValueError('目标目录超出知识库范围')
    dest.mkdir(parents=True, exist_ok=True)
    return dest

def unique_stem(folder: Path, stem: str, ext: str) -> str:
    cand = stem
    n = 2
    while (folder / (cand + ext)).exists() or catalog.speech.sidecars(folder / (cand + ext)):
        cand = f'{stem} ({n})'
        n += 1
    return cand

def _ffmpeg_dir() -> str:
    return str(Path(media_v1.exe('ffmpeg')).parent)

def _yt_dlp():
    try:
        import yt_dlp
        return yt_dlp
    except ImportError as exc:
        raise RuntimeError('未安装 yt-dlp，请先在运行环境中安装') from exc

def probe_url(url: str) -> dict:
    u = check_url(url)
    yt_dlp = _yt_dlp()
    opts = dict(
        quiet=True,
        no_warnings=True,
        noplaylist=True,
        skip_download=True,
        socket_timeout=20,
        ffmpeg_location=_ffmpeg_dir(),
    )
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(u, download=False)
    except Exception as exc:
        raise ValueError('解析失败：' + str(exc).splitlines()[-1][:220]) from exc
    if not info:
        raise ValueError('未能从该链接解析出视频信息')
    if info.get('_type') == 'playlist' and info.get('entries'):
        entries = [e for e in info['entries'] if e]
        if not entries:
            raise ValueError('该合集链接中没有可下载条目')
        info = entries[0]
    subs = sorted(k for k in (info.get('subtitles') or {}).keys() if k != 'live_chat')
    return dict(
        title=str(info.get('title') or '未命名视频')[:160],
        uploader=str(info.get('uploader') or info.get('channel') or '')[:80],
        duration=int(info.get('duration') or 0),
        site=str(info.get('extractor_key') or info.get('extractor') or '')[:40],
        subtitles=subs[:12],
        url=u,
    )

def download_url(url: str, shelf: str, quality: str = '720p', subtitles: bool = True, subfolder: str = '', on_progress=None) -> dict:
    u = check_url(url)
    if quality not in QUALITIES:
        quality = '720p'
    dest = resolve_target(shelf, subfolder)
    folder_id = dest.stat().st_ino
    yt_dlp = _yt_dlp()

    def hook(d):
        if not on_progress:
            return
        st = d.get('status')
        if st == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            done = d.get('downloaded_bytes') or 0
            pct = round(100.0 * done / total, 1) if total else 0.0
            on_progress(dict(
                stage='downloading',
                percent=min(99.5, pct),
                downloaded=int(done),
                total=int(total),
                speed=float(d.get('speed') or 0),
                eta=int(d.get('eta') or 0),
            ))
        elif st == 'finished':
            on_progress(dict(stage='merging', percent=99.5))

    with tempfile.TemporaryDirectory(prefix='fetch_', dir=source.cache) as tmp:
        tmp_dir = Path(tmp)
        opts = dict(
            quiet=True,
            no_warnings=True,
            noplaylist=True,
            format=QUALITIES[quality],
            outtmpl=str(tmp_dir / 'media.%(ext)s'),
            ffmpeg_location=_ffmpeg_dir(),
            progress_hooks=[hook],
            socket_timeout=25,
            retries=3,
            fragment_retries=3,
        )
        if quality != 'audio':
            opts['merge_output_format'] = 'mp4'
        if subtitles:
            opts.update(
                writesubtitles=True,
                writeautomaticsub=False,
                subtitleslangs=['zh-Hans', 'zh-CN', 'zh', 'en'],
                subtitlesformat='srt/vtt/best',
            )
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(u, download=True)
        except Exception as exc:
            raise ValueError('下载失败：' + str(exc).splitlines()[-1][:220]) from exc

        if info and info.get('_type') == 'playlist' and info.get('entries'):
            entries = [e for e in info['entries'] if e]
            info = entries[0] if entries else info
        title = clean_name((info or {}).get('title') or 'video')

        media_files = [p for p in tmp_dir.iterdir() if p.is_file() and p.suffix.lower() in media_v1.MEDIA]
        if not media_files:
            raise ValueError('下载完成但未生成可识别的音视频文件')
        main_file = max(media_files, key=lambda x: x.stat().st_size)
        if catalog.safe(dest).stat().st_ino != folder_id:
            raise ValueError('下载期间目标目录已变化，请重新选择')
        if not main_file.stat().st_size or main_file.is_symlink():
            raise ValueError('下载未生成有效的普通文件')
        ext = main_file.suffix.lower()
        saved_subs = []
        # On Windows rename refuses to overwrite, including a concurrent external copy.
        # Never fall back to a direct copy into an existing destination.
        for _ in range(20):
            stem = unique_stem(dest, title, ext)
            final_media = catalog.safe(dest / (stem + ext))
            try:
                main_file.rename(final_media)
                break
            except FileExistsError:
                continue
        else:
            raise ValueError('目标目录持续发生同名冲突')
        for sf in tmp_dir.iterdir():
            if (sf.is_file() and not sf.is_symlink() and sf.name.startswith('media.')
                    and sf.suffix.lower() in ('.srt', '.vtt', '.ass', '.ssa')):
                tail = sf.name[len('media'):]
                target_sub = catalog.safe(dest / (stem + tail))
                try:
                    sf.rename(target_sub)
                except FileExistsError:
                    continue
                saved_subs.append(target_sub.relative_to(source.docs).as_posix())

    if shelf != catalog.INBOX:
        with catalog.connection() as c:
            media_v1.register(c, final_media)
    (source.root / 'Background/complete.json').unlink(missing_ok=True)
    return dict(
        path=final_media.relative_to(source.docs).as_posix(),
        title=title,
        size=final_media.stat().st_size,
        subtitles=saved_subs,
    )
