"""Course profile selection and defaults shared by planning, reports and the desktop."""
from copy import deepcopy
import json
from pathlib import Path

import source
from source import atomic, root

DEFAULT_STYLE = {
    'mode': '自动判断',
    'scope': '全部内容',
    'format': 'Markdown 文件 (.md)',
    'detail': '标准精讲',
    'tone': '循序讲解',
    'addons': ['重点标注', '表格对比', '易混辨析', '来源标注'],
    'custom': '',
    'studio': {},
}


def profiles():
    path = source.root / 'Background/study_profiles.json'
    return json.loads(path.read_text('utf8')) if path.exists() else dict(schemes={}, bindings={})


def bound_style(target, default):
    course = Path(target).parts[0] if Path(target).parts else ''
    state = profiles()
    saved = state.get('courses', {}).get(course)
    if saved is None:
        saved = state['schemes'].get(state['bindings'].get(course), {})
    return {**default, **saved}


def load_style() -> dict:
    p = root / 'Background/style_pref.json'
    data = deepcopy(DEFAULT_STYLE)
    if p.is_file():
        try:
            raw = json.loads(p.read_text('utf-8'))
            if isinstance(raw, dict):
                for k in ('mode', 'scope', 'format', 'detail', 'tone', 'custom'):
                    if isinstance(raw.get(k), str):
                        data[k] = raw[k].strip()[:3000 if k=='custom' else 800]
                if isinstance(raw.get('studio'), dict):
                    data['studio'] = raw['studio']
                if isinstance(raw.get('addons'), list):
                    data['addons'] = [str(x).strip() for x in raw['addons'] if str(x).strip()][:32]
        except Exception:
            pass
    return data


def clean_style(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError('样式配置无效')
    data = deepcopy(DEFAULT_STYLE)
    for k in ('mode', 'scope', 'format', 'detail', 'tone', 'custom'):
        if k in raw:
            data[k] = str(raw[k] or '').strip()[:3000 if k=='custom' else 800]
    if 'addons' in raw:
        if not isinstance(raw['addons'], list):
            raise ValueError('addons 应为数组')
        data['addons'] = [str(x).strip() for x in raw['addons'] if str(x).strip()][:32]
    if isinstance(raw.get('studio'), dict):
        data['studio'] = raw['studio']
    return data


def save_style(raw: dict) -> dict:
    data = clean_style(raw)
    atomic(root / 'Background/style_pref.json', json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))
    return data


def get_style() -> dict:
    """读取用户在管理中心保存的全局归纳设置与自定义需求。"""
    return load_style()
