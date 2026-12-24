import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import tomllib
import unittest
from unittest.mock import patch

import components
import mcp_clients


class Installation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / '中文 目录'
        self.root.mkdir()

    def test_client_merge_and_conflicts(self):
        for client, key, reader in [('codex', 'mcp_servers', tomllib.loads), ('vscode', 'servers', json.loads)]:
            target = self.root / client
            old = '[mcp_servers.other]\ncommand="x"' if client == 'codex' else '{"servers":{"other":{"command":"x"}}}'
            target.write_text(old)
            for _ in range(2):
                mcp_clients.install_json_client(client, self.root, target)
            cfg = reader(target.read_text('utf8'))[key]
            self.assertEqual(cfg['other']['command'], 'x')
            self.assertIn('rag.py', cfg['local_rag']['args'][-1])
            conflict = old.replace('other', 'local_rag')
            target.write_text(conflict)
            with self.assertRaises(ValueError):
                mcp_clients.install_json_client(client, self.root, target)
            self.assertEqual(target.read_text(), conflict)

    def test_interrupted_transfer_resumes_over_http(self):
        data = b'abcdefgh'
        ranges = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                ranges.append(self.headers.get('Range'))
                self.send_response(200 if len(ranges) == 1 else 206)
                if len(ranges) > 1:
                    self.send_header('Content-Range', 'bytes 3-7/8')
                self.end_headers()
                self.wfile.write(data[:3] if len(ranges) == 1 else data[3:])

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        target = self.root / 'model'
        spec = ('model', 8, hashlib.sha256(data).hexdigest(), f'http://127.0.0.1:{server.server_port}/')
        components.fetch(target, spec, False, threading.Event(), lambda *a: None)
        self.assertEqual(target.read_bytes(), data)
        self.assertEqual(ranges, [None, 'bytes=3-'])

    def test_corrupt_or_wrong_range_never_replaces_previous_model(self):
        target = self.root / 'model'
        target.write_bytes(b'old')
        part = target.with_suffix('.part')
        cancel = threading.Event()
        with patch('components.urllib.request.urlopen') as op, patch.object(cancel, 'wait', return_value=False):
            res = op.return_value.__enter__.return_value
            res.status = 206
            res.headers = {'Content-Range': 'bytes 0-2/3'}
            spec = ('model', 3, hashlib.sha256(b'abc').hexdigest(), 'https://example.org/file')
            part.write_bytes(b'a')
            with self.assertRaisesRegex(RuntimeError, 'E_RANGE'):
                components.fetch(target, spec, False, cancel, lambda *a: None)
            self.assertEqual(part.read_bytes(), b'a')
            res.status = 200
            res.read.side_effect = [b'bad', b''] * 3
            with self.assertRaisesRegex(RuntimeError, 'E_HASH'):
                components.fetch(target, spec, False, cancel, lambda *a: None)
            self.assertEqual(target.read_bytes(), b'old')
            self.assertFalse(part.exists())
