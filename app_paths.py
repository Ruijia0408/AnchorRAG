"""Resolve program and data paths without creating directories or opening databases."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_VERSION = (ROOT / 'VERSION').read_text('utf-8').strip() if (ROOT / 'VERSION').is_file() else '1.0.0'


def location(key, filename, default):
    cfg = ROOT / filename
    value = os.environ.get(key) or (cfg.read_text('utf-8-sig').strip() if cfg.is_file() else '')
    if not value:
        return default
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError(f'{filename} 需要绝对路径')
    return path.resolve()


DATA = location('ANCHORRAG_DATA', 'data-root.txt', ROOT)
MODELS = location('ANCHORRAG_MODELS', 'model-root.txt', DATA / 'models')
ENGINE = DATA / 'engine'
DOCS = DATA / 'Documents'
CACHE = DATA / 'Archive'
REPORTS = DATA / 'Reports'
BACKGROUND = DATA / 'Background'
DB_PATH = DATA / 'knowledge.sqlite'


def initialize(data=DATA):
    """Create only the existing startup directories, never a model or report tree."""
    for name in ('Archive', 'Documents', 'Background'):
        (data / name).mkdir(parents=True, exist_ok=True)
