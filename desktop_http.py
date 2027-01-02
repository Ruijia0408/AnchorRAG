"""Loopback transport. Credentials and idle deadline belong to one listening server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time

from release_files import CONSOLE_SCRIPTS

STATIC_FILES = CONSOLE_SCRIPTS | {
    'index.html',
    'style.css', 'v6.css', 'logo.svg',
    'inbox.svg', 'manual.svg', 'manifest.json',
}
MIME_TYPES = {
    'html': 'text/html; charset=utf-8',
    'js': 'application/javascript; charset=utf-8',
    'css': 'text/css; charset=utf-8',
    'svg': 'image/svg+xml',
    'json': 'application/manifest+json; charset=utf-8',
}
CSP_HEADER = (
    "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "connect-src 'self'; img-src 'self' blob: data:; manifest-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, fmt: str = 'application/json; charset=utf-8', code: int = 200) -> None:
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', fmt)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header('Content-Security-Policy', CSP_HEADER)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        name = 'index.html' if self.path == '/' else self.path[1:]
        if self.headers.get('Host') != self.server.host or name not in STATIC_FILES:
            self.send({}, code=404)
            return
        self.send((self.server.assets / name).read_bytes(), MIME_TYPES[name.rsplit('.', 1)[-1]])

    def do_POST(self) -> None:
        server = self.server
        if self.headers.get('Host') != self.server.host or self.headers.get('Origin') != f'http://{self.server.host}':
            self.send({'error': '非本机会话'}, code=403)
            return
        key = self.headers.get('X-Session', '')
        if self.path == '/session':
            with server.auth:
                if server.boot and key.isascii() and secrets.compare_digest(key, server.boot):
                    server.boot = None
                    self.send({'key': server.token})
                    return
        if not key.isascii() or not secrets.compare_digest(key, server.token):
            self.send({'error': '本地会话无效，请重新启动控制台'}, code=403)
            return
        server.last = time.monotonic()
        try:
            length = int(self.headers.get('Content-Length', 0))
            if server.update_snapshot()['stage'] == 'installing' and self.path != '/pulse':
                raise ValueError('正在安装新版，请稍后重试')
            if self.path == '/import':
                result = server.ingest(self, self.headers['X-File'], length)
            else:
                if not 0 <= length <= (8 * 1024 * 1024 if self.path == '/documents' else 150000):
                    raise ValueError('请求过大')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('请求无效')
                result = server.dispatch(self.path[1:], data)
            if isinstance(result, bytes):
                self.send(result, 'image/png' if self.path == '/videoFrame' else 'image/jpeg')
            else:
                self.send(result)
        except (ConnectionError, BrokenPipeError):
            pass
        except Exception as exc:
            self.send({'error': str(exc)[:280]}, code=400)


class ConsoleServer(ThreadingHTTPServer):
    def __init__(self, *, assets, dispatch, ingest, update_snapshot):
        self.assets = assets
        self.dispatch = dispatch
        self.ingest = ingest
        self.update_snapshot = update_snapshot
        self.auth = threading.Lock()
        self.token = secrets.token_urlsafe(32)
        self.boot = secrets.token_urlsafe(32)
        self.last = time.monotonic()
        super().__init__(('127.0.0.1', 0), Handler)
        self.host = f'127.0.0.1:{self.server_port}'
