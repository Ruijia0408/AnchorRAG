"""Generate and install ready-to-use MCP configs for all supported AI clients."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcp_clients as mc


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Generate and install AnchorRAG configs (DeepSeek Harness, Antigravity, Claude Desktop, Cursor).'
    )
    parser.add_argument(
        '--install',
        choices=('dsh', 'antigravity', 'claude', 'cursor', 'codex', 'vscode'),
        help='Idempotently write AnchorRAG config into the target AI tool (with .bak backup).',
    )
    parser.add_argument('--install-dsh', action='store_true', help='Alias for --install dsh')
    parser.add_argument('--profile', default='', help='DeepSeek Harness profile name (e.g. web); empty = global')
    args = parser.parse_args()

    out_dsh = ROOT / 'dsh_cordis.patch.generated.yml'
    out_dsh.write_text(mc.render_dsh_yaml(ROOT), encoding='utf-8')
    print(f'[1/2] Generated DeepSeek Harness YAML : {out_dsh}')

    out_json = ROOT / 'mcp_config.generated.json'
    out_json.write_text(mc.render_standard_json(ROOT), encoding='utf-8')
    print(f'[2/2] Generated Standard JSON         : {out_json}')

    install_target = 'dsh' if args.install_dsh else args.install
    if install_target == 'dsh':
        installed = mc.install_dsh(ROOT, profile=args.profile)
        print(f'[OK]  Installed DeepSeek Harness      : {installed}')
    elif install_target in ('antigravity', 'claude', 'cursor', 'codex', 'vscode'):
        installed = mc.install_json_client(install_target, ROOT)
        print(f'[OK]  Installed {install_target:<22}: {installed}')


if __name__ == '__main__':
    main()
