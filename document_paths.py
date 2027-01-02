"""Document discovery with an explicit library root, no database or model imports."""
from pathlib import Path
import re
import stat

MEDIA = set('.mp4 .m4v .mkv .mov .webm .avi .mp3 .m4a .wav .flac .aac .opus .ogg .m4b .wma .wmv .ts'.split())
images = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
allowed = images | {'.pdf', '.pptx', '.docx', '.md', '.txt'}

_RE_DIGITS = re.compile(r'(\d+)')


def natural(value) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in _RE_DIGITS.split(str(value))]


def discover(docs: Path, folder, media_types):
    if not docs.is_dir():
        if media_types:
            raise OSError('资料目录不可用，暂停同步')
        return [], []
    docs_resolved = docs.resolve()
    found, media = [], []
    # Only traverse the requested course. Preserve paths relative to the library.
    root = docs if folder is None else docs / folder.resolve().relative_to(docs_resolved)

    def fail(error):
        raise error

    # rglob suppresses scandir errors. Never reconcile an incomplete full snapshot.
    if media_types:
        entries = (base / name for base, _, names in root.walk(on_error=fail) for name in names)
    else:
        entries = (root,) if root != docs and root.is_file() else root.rglob('*')
    for p in entries:
        suffix = p.suffix.lower()
        if p.name.startswith('~$') or (suffix not in allowed and suffix not in media_types):
            continue
        rel = p.relative_to(docs)
        if rel.parts[0].casefold() == '00_自动归类':
            continue
        regular = stat.S_ISREG(p.stat().st_mode) if media_types else p.is_file()
        if regular and p.resolve().is_relative_to(docs_resolved):
            (media if suffix in media_types else found).append(p)
    found.sort(key=natural)
    return found, media
