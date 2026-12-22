"""Generate a ready-to-use MCP configuration JSON pointing to this LocalRAG checkout."""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_PY = ROOT / '.venv' / 'Scripts' / 'python.exe'
PY = str(VENV_PY if VENV_PY.is_file() else Path(sys.executable))
RAG = str(ROOT / 'rag.py')

config = {
    'mcpServers': {
        'local_rag': {
            'command': PY,
            'args': ['-X', 'utf8', RAG],
            'env': {
                'PYTHONUTF8': '1',
            },
        }
    }
}

out = ROOT / 'mcp_config.generated.json'
out.write_text(json.dumps(config, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(f'Generated MCP config: {out}')
