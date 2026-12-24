"""Unified AI client integration generator and idempotent installer for AnchorRAG.

Supported clients (all support one-click safe install with .bak backup):
- DeepSeek Harness (dsh): Cordis YAML patch ($DSH_HOME/cordis.patch.yml)
- Antigravity: ~/.gemini/antigravity/mcp_config.json (mcpServers JSON)
- Claude Desktop: %APPDATA%/Claude/claude_desktop_config.json (mcpServers JSON)
- Cursor: ~/.cursor/mcp.json (mcpServers JSON)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from dbcore import ROOT, atomic_write

SERVER_NAME = 'local_rag'
MARKER_BEGIN = '# >>> AnchorRAG MCP (auto-managed) >>>'
MARKER_END = '# <<< AnchorRAG MCP (auto-managed) <<<'

_RE_PROFILE = re.compile(r'^[A-Za-z0-9_-]{1,40}$')


def resolve_python(root: Path = ROOT) -> Path:
    for rel in ('runtime/python.exe', '.venv/Scripts/python.exe', 'runtime/Scripts/python.exe', '.venv/bin/python'):
        cand = root / rel
        if cand.is_file():
            return cand
    return Path(sys.executable)


def runtime_spec(root: Path = ROOT) -> dict:
    """Return canonical stdio command specification with POSIX-style paths."""
    return {
        'server_name': SERVER_NAME,
        'command': resolve_python(root).as_posix(),
        'args': ['-X', 'utf8', (root / 'rag.py').as_posix()],
        'cwd': root.as_posix(),
        'env': {'PYTHONUTF8': '1'},
    }


def _yaml_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_dsh_yaml(root: Path = ROOT) -> str:
    spec = runtime_spec(root)
    return '\n'.join([
        MARKER_BEGIN,
        '- insert:',
        '    - id: mcp-anchorrag',
        "      name: '@deepseek-ai/dsh-mcp-client'",
        '      config:',
        f"        serverName: {spec['server_name']}",
        '        transport: stdio',
        f"        command: {_yaml_quote(spec['command'])}",
        '        args:',
        *(f'          - {_yaml_quote(a)}' for a in spec['args']),
        f"        cwd: {_yaml_quote(spec['cwd'])}",
        '        env:',
        *(f'          {k}: {_yaml_quote(v)}' for k, v in spec['env'].items()),
        MARKER_END,
        '',
    ])


def standard_entry(root: Path = ROOT) -> dict:
    spec = runtime_spec(root)
    return {
        'command': spec['command'],
        'args': spec['args'],
        'env': spec['env'],
    }


def render_standard_json(root: Path = ROOT) -> str:
    payload = {'mcpServers': {SERVER_NAME: standard_entry(root)}}
    return json.dumps(payload, ensure_ascii=False, indent=2) + '\n'


def dsh_home() -> Path:
    env_home = os.environ.get('DSH_HOME', '').strip()
    return Path(env_home).expanduser() if env_home else (Path.home() / '.dsh')


def json_client_path(client: str) -> Path:
    home = Path.home()
    appdata = Path(os.environ.get('APPDATA', str(home / 'AppData/Roaming')))
    mapping = {
        'antigravity': home / '.gemini' / 'antigravity' / 'mcp_config.json',
        'claude': appdata / 'Claude' / 'claude_desktop_config.json',
        'codex': Path(os.environ.get('CODEX_HOME') or home / '.codex') / 'config.toml',
        'vscode': appdata / 'Code/User/mcp.json',
        'cursor': home / '.cursor' / 'mcp.json',
    }
    if client not in mapping:
        raise ValueError(f'不支持的客户端：{client}')
    return mapping[client]


def install_dsh(root: Path = ROOT, profile: str = '', home_dir: Path | None = None) -> Path:
    prof = (profile or '').strip()
    if prof and not _RE_PROFILE.fullmatch(prof):
        raise ValueError('无效的 DeepSeek Harness profile 名称')
    home = home_dir or dsh_home()
    target = (home / 'profiles' / prof / 'cordis.patch.yml') if prof else (home / 'cordis.patch.yml')
    target.parent.mkdir(parents=True, exist_ok=True)
    block = render_dsh_yaml(root)
    if target.is_file():
        old = target.read_text(encoding='utf-8')
        shutil.copy2(target, target.with_suffix('.yml.bak'))
        pattern = re.compile(re.escape(MARKER_BEGIN) + r'.*?' + re.escape(MARKER_END) + r'\n?', re.S)
        if pattern.search(old):
            new_text = pattern.sub(block, old)
        elif 'id: mcp-anchorrag' in old:
            raise ValueError(f'{target} 中已存在手动配置的 id: mcp-anchorrag，请先手动合并或移除')
        else:
            sep = '\n' if old and not old.endswith('\n') else ''
            gap = '\n' if old.strip() else ''
            new_text = old + sep + gap + block
    else:
        new_text = block
    target.write_text(new_text, encoding='utf-8')
    return target


def client_preview(client, root):
    entry = standard_entry(root)
    if client == 'codex':
        return ('[mcp_servers.local_rag]\ncommand = ' + json.dumps(entry['command'], ensure_ascii=False)
                + '\nargs = ' + json.dumps(entry['args'], ensure_ascii=False) + '\n')
    if client == 'vscode':
        return json.dumps({'servers': {SERVER_NAME: dict(entry, type='stdio')}}, indent=2, ensure_ascii=False)
    return render_standard_json(root)


def install_codex(target, root):
    import tomllib
    old = target.read_text('utf-8-sig') if target.exists() else ''
    block = client_preview('codex', root)
    before = tomllib.loads(old).get('mcp_servers', {})
    if SERVER_NAME in before:
        if before[SERVER_NAME] == tomllib.loads(block)['mcp_servers'][SERVER_NAME]:
            return target
        raise ValueError('Codex 已有同名配置，请手动合并，原文件已保留')
    merged = old + '\n' + block
    tomllib.loads(merged)
    if target.exists():
        shutil.copy2(target, target.with_suffix('.toml.bak'))
    atomic_write(target, merged.encode())
    return target


def install_json_client(client: str, root: Path = ROOT, config_file: Path | None = None) -> Path:
    """Idempotently merge local_rag into a standard mcpServers JSON config (auto .bak backup)."""
    target = config_file or json_client_path(client)
    target.parent.mkdir(parents=True, exist_ok=True)
    if client == 'codex':
        return install_codex(target, root)
    field = 'servers' if client == 'vscode' else 'mcpServers'
    data: dict = {}
    if target.is_file():
        raw = target.read_text(encoding='utf-8').strip()
        if raw:
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                raise ValueError(f'原有配置文件不是有效 JSON，未覆盖：{target}') from exc
            if not isinstance(parsed, dict):
                raise ValueError(f'原有配置文件格式异常，未覆盖：{target}')
            data = parsed

    servers = data.get(field)
    if servers is None:
        servers = {}
        data[field] = servers
    elif not isinstance(servers, dict):
        raise ValueError(f'{target} 中的 mcpServers 字段不是对象，未覆盖')

    entry = json.loads(client_preview(client, root))[field][SERVER_NAME]
    if servers.get(SERVER_NAME) == entry:
        return target
    if client == 'vscode' and SERVER_NAME in servers:
        raise ValueError('VS Code 已有同名配置，请手动合并')
    if target.exists():
        shutil.copy2(target, target.with_suffix('.json.bak'))
    servers[SERVER_NAME] = entry
    atomic_write(target, (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode())
    return target


def _json_has_anchorrag(path: Path, client='') -> bool:
    if not path.is_file():
        return False
    try:
        if client == 'codex':
            import tomllib
            return SERVER_NAME in tomllib.loads(path.read_text('utf-8-sig')).get('mcp_servers', {})
        data = json.loads(path.read_text(encoding='utf-8'))
        if client == 'vscode':
            return SERVER_NAME in data.get('servers', {})
        return isinstance(data, dict) and isinstance(data.get('mcpServers'), dict) and SERVER_NAME in data['mcpServers']
    except Exception:
        return False


def inspect_clients(root: Path = ROOT) -> dict:
    """Return rendered configs and local detection status for all supported AI clients."""
    home = dsh_home()
    global_yml = home / 'cordis.patch.yml'
    dsh_installed = global_yml.is_file() and 'mcp-anchorrag' in global_yml.read_text('utf-8', errors='ignore')
    prof_dir = home / 'profiles'
    profiles = (
        sorted(p.name for p in prof_dir.iterdir() if p.is_dir() and not p.name.startswith('.') and p.name != 'node_modules')
        if prof_dir.is_dir()
        else []
    )
    if 'web' not in profiles:
        profiles.insert(0, 'web')

    json_clients = {}
    for cid in ('antigravity', 'claude', 'cursor', 'codex', 'vscode'):
        cfg_path = json_client_path(cid)
        json_clients[cid] = {
            'path': str(cfg_path),
            'exists': cfg_path.parent.is_dir(),
            'installed': _json_has_anchorrag(cfg_path, cid),
            'preview': client_preview(cid, root),
        }

    return {
        'server_name': SERVER_NAME,
        'dsh_yaml': render_dsh_yaml(root),
        'generic_json': render_standard_json(root),
        'dsh_home': str(home),
        'dsh_exists': home.is_dir(),
        'dsh_global_installed': dsh_installed,
        'dsh_profiles': profiles[:12],
        'clients': json_clients,
    }
