"""Behavior at the CLI, package and retrieval boundaries (isolated checkout only)."""
import ast
import asyncio
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import release_files

ROOT = Path(__file__).resolve().parents[1]


def run_isolated(args, data, stdin=None):
    env = dict(os.environ, ANCHORRAG_DATA=str(data), ANCHORRAG_MODELS=str(data / 'models'))
    return subprocess.run([sys.executable, '-B', '-X', 'utf8', *args], cwd=ROOT, env=env,
                          capture_output=True, input=stdin, encoding='utf8', timeout=40)


class Contracts(unittest.TestCase):
    def test_synthetic_reader_discovery_and_cached_extraction(self):
        import document_paths
        from page_formats import TextReader
        import pages3

        def factory(path, digest):
            return TextReader(path, lambda p: p.read_text('utf8').split('|'))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            sample = root / 'course' / 'sample.DEMO'
            sample.parent.mkdir()
            sample.write_text('alpha|beta', 'utf8')
            with patch.object(document_paths, 'allowed', document_paths.allowed | {'.demo'}), \
                    patch.dict(pages3.READER_FACTORIES, {'.demo': factory}), \
                    patch.object(pages3, 'store', root / 'cache'), patch('structure.lookup', return_value=None):
                self.assertIn(sample, document_paths.discover(root, None, ())[0])
                self.assertEqual(pages3.length(sample), 2)
                page = pages3.extract(sample, 2)
                self.assertEqual(page['text'], 'beta')
                self.assertEqual(pages3.extract(sample, 2), page)

    def test_custom_fact_rule_retains_ambiguity(self):
        import fact_check

        def color(s):
            if s in ('sample red', 'sample blue'):
                yield ('color', 'sample'), s.split()[1], s, s

        with patch.object(fact_check, 'SENTENCE_RULES', fact_check.SENTENCE_RULES + (color,)):
            audit = fact_check.Audit([(1, 'sample red', ())])
            audit.add('sample blue', {'file': 'example'})
            self.assertEqual(audit.result()['fact_conflicts'][0]['kind'], 'color')
            audit.add('sample red', {'file': 'example'})
            self.assertEqual(audit.result()['fact_ambiguous'], 1)
            self.assertFalse(audit.result()['fact_conflicts'])

    def test_scorer_replacement_preserves_backend_label(self):
        import numpy as np
        from retrieval_evidence import Scope
        from retrieval_ranking import Query, Scorer, rank_origin
        scorer = Scorer(lambda q: np.ones(1), Mock(), lambda q, texts: [0, 1], 'demo')
        query = Query('missing', 2, False, True, scorer)
        lexical = Mock()
        lexical.get_scores.return_value = np.zeros(2)
        corpus = ([(1, 'alpha'), (2, 'beta')], np.array([[1.], [0.]]), lexical)
        result = {'warnings': []}
        ranked = rank_origin(None, Scope.resolve(ROOT, '', str), query, corpus,
                             locations=[], result=result, mark=Mock())
        self.assertEqual(list(ranked), [1, 0])
        self.assertEqual(result, {'warnings': [], 'ranking': 'demo'})
        scorer.score.assert_not_called()

    def test_path_resolution_is_read_only_and_startup_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            data = root / 'new'
            p = run_isolated(['-c', 'import app_paths'], data)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertFalse(data.exists())
            p = run_isolated(['-c', 'import dbcore; dbcore.initialize()'], data)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual({x.name for x in data.iterdir()}, {'Archive', 'Documents', 'Background'})
            blocked = root / 'file'
            blocked.write_bytes(b'original')
            p = run_isolated(['-c', 'import dbcore'], blocked)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(blocked.read_bytes(), b'original')
            self.assertNotEqual(run_isolated(['-c', 'import app_paths'], Path('relative')).returncode, 0)

    def test_no_entrypoint_back_edges(self):
        for name in ('structure', 'fact_retrieval', 'retrieval_runtime', 'personal',
                     'video_align', 'library3', 'app_paths', 'release_files'):
            tree = ast.parse((ROOT / (name + '.py')).read_text('utf8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, ('rag', 'control'), name)
                if isinstance(node, ast.Import):
                    self.assertFalse({'rag', 'control'} & {m.name for m in node.names}, name)

    def test_shared_runtime_even_when_launched_as_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = run_isolated(['-c', """
import runpy, sys
import retrieval_runtime as runtime
entry = runpy.run_path('rag.py', run_name='test_cli')
assert 'rag' not in sys.modules
import rag
for name in ('model', 'vector', 'rank_batch', '_IDX_CACHE'):
    assert entry[name] is getattr(rag, name) is getattr(runtime, name)
assert entry['_query_vector'] is runtime.query_vector
assert entry['_cached_corpus'] is runtime.cached_corpus
"""], Path(tmp).resolve())
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_concurrent_first_load_uses_one_model(self):
        import retrieval_runtime as rt
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        import time
        rt.model.cache_clear()
        self.addCleanup(rt.model.cache_clear)
        start = Barrier(4, timeout=10)
        def get():
            start.wait()
            return rt.model('rank')
        def load(*args, **kwargs):
            time.sleep(0.04)
            return object()
        with patch.object(rt, 'Tokenizer'), patch.object(rt.ort, 'InferenceSession', side_effect=load) as load_model, \
                patch('asr_policy.cpu_threads', return_value=1), patch('auto_tune.threads', return_value=1), \
                ThreadPoolExecutor(max_workers=4) as pool:
            results = [f.result() for f in [pool.submit(get) for _ in range(4)]]
        self.assertTrue(all(x is results[0] for x in results))
        load_model.assert_called_once()

    def test_injected_backend_fallback_and_cancellation(self):
        import numpy as np
        from fact_retrieval import Index
        from fact_sources import Evidence
        docs = [Evidence(t, dict(file='a', basis='page_text', page=n, unit=n))
                for n,t in enumerate(('first', 'second'), 1)]
        backend = Mock()
        backend.session.side_effect = nullcontext
        backend.query_vector.return_value = np.ones(1)
        backend.batch_scores.return_value = (0., 1.)
        index = Index(docs, backend=backend)
        self.assertIs(index.find('first', ())[0][0], docs[1])
        self.assertTrue(index.used_dense)
        backend.batch_scores.side_effect = RuntimeError('offline')
        degraded = Index(docs, backend=backend)
        self.assertIs(degraded.find('first', ())[0][0], docs[0])
        self.assertFalse(degraded.dense)
        self.assertTrue(degraded.warnings)
        backend.batch_scores.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            Index(docs, backend=backend).find('first', ())
        self.assertEqual(backend.session.call_count, 3)
        Index(docs, enabled=False, backend=backend).find('first', ())
        self.assertEqual(backend.session.call_count, 3)

    def test_real_index_scope_batch_fallback_and_changed_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = run_isolated(['-c', """
from contextlib import closing
import sqlite3
from unittest.mock import patch
import numpy as np
import rag

def vec(text):
    return np.array([1., float('mass' in text)], dtype='float32')

a, b = rag.docs / 'A', rag.docs / 'B'
a.mkdir()
b.mkdir()
for path, value in [(a/'first.txt',10), (a/'second.txt',10), (b/'other.txt',20)]:
    path.write_text(f'sample mass is {value} mg.', encoding='utf8')
with (patch.object(rag, 'vector', side_effect=vec),
      patch.object(rag, '_query_vector', side_effect=vec),
      patch.object(rag, '_score', return_value=1.),
      patch.object(rag, '_batch_scores', side_effect=RuntimeError('batch failure'))):
    with closing(sqlite3.connect(rag.DB_PATH)) as db:
        assert not rag.sync(db)
    result = rag.search('mass', scope='A', check_image=False, batch_rank=True)
    assert any('batch failure' in w for w in result['warnings']), result
    assert len(result['hits']) == 1, result
    hit = result['hits'][0]
    assert hit['file'] == str((a/'first.txt').relative_to(rag.docs)), hit
    assert hit['also'] == [(str((a/'second.txt').relative_to(rag.docs)), 1, 1)], hit
    (a/'first.txt').write_text('replaced', encoding='utf8')
    remaining = rag.search_index('mass', scope='A', refresh=False)['hits']
    assert len(remaining) == 1 and remaining[0]['file'] == hit['also'][0][0], remaining
    assert not remaining[0]['also']
"""], Path(tmp).resolve())
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_console_process_creates_folder_once(self):
        from http.client import HTTPConnection
        from urllib.parse import urlsplit

        async def exercise(data):
            env = dict(os.environ, ANCHORRAG_DATA=str(data), ANCHORRAG_MODELS=str(data / 'models'))
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-B', '-X', 'utf8', 'control.py', '--test', cwd=ROOT, env=env,
                stdout=asyncio.subprocess.PIPE)
            try:
                url = urlsplit((await asyncio.wait_for(proc.stdout.readline(), 30)).decode().strip())
                self.assertEqual(url.hostname, '127.0.0.1')

                def call(path, key, body):
                    conn = HTTPConnection(url.netloc, timeout=10)
                    try:
                        conn.request('POST', path, json.dumps(body), {
                            'Origin': 'http://' + url.netloc, 'X-Session': key})
                        response = conn.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        conn.close()

                status, session = call('/session', url.fragment, {})
                self.assertEqual(status, 200)
                self.assertEqual(call('/session', url.fragment, {})[0], 403)
                body = dict(parent='Course', name='Unit')
                status, reply = call('/mkdir', session['key'], body)
                self.assertEqual(status, 200, reply)
                self.assertTrue((data / 'Documents/Course/Unit').is_dir())
                self.assertEqual(call('/mkdir', session['key'], body)[0], 400)
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await asyncio.wait_for(proc.communicate(), 10)

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp).resolve()
            (data / 'Documents/Course').mkdir(parents=True)
            asyncio.run(exercise(data))

    def test_desktop_actions_remain_available(self):
        import control
        found = control.ACTIONS.names
        expected = set("""
            assign backupMode backupNow backups cancelDownload checkUpdate chooseImport correct
            create diagnose dismissSetup documents exportDiagnostics feedback fetchStatus fetchUrl
            folder home image index info installClient installDsh installUpdate machine materialNote
            mcpConfig memoryWindow mkdir model modelCatalog monitor openRelease openShelf pasteImport
            probeUrl pulse purgeRemoved quality readingPage resetSettings restoreCopy saveStyle
            settings setupProbe startDownload studio theme transcript undo updateMode verify videoFrame
        """.split())
        self.assertFalse(expected - found, expected - found)

    def test_mcp_stdio_schema_and_memory_permissions(self):
        messages = [
            dict(id=1, method='initialize', params=dict(protocolVersion='2025-06-18',
                 capabilities={}, clientInfo=dict(name='tests', version='1'))),
            dict(method='notifications/initialized'),
            dict(id=2, method='tools/list', params={}),
        ]

        async def exchange(data):
            # Keep stdin open until the response arrives. EOF can cancel in-flight MCP work.
            env = dict(os.environ, ANCHORRAG_DATA=str(data), ANCHORRAG_MODELS=str(data / 'models'))
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-B', '-X', 'utf8', 'rag.py', cwd=ROOT, env=env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

            async def send(msg):
                proc.stdin.write((json.dumps(dict(jsonrpc='2.0', **msg)) + '\n').encode())
                await proc.stdin.drain()

            async def receive(request_id):
                while line := await proc.stdout.readline():
                    obj = json.loads(line)
                    if obj.get('id') == request_id:
                        self.assertNotIn('error', obj)
                        return obj
                self.fail(f'MCP closed before response {request_id}')

            try:
                async with asyncio.timeout(40):
                    await send(messages[0])
                    await receive(1)
                    await send(messages[1])
                    await send(messages[2])
                    return await receive(2)
            finally:
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
                    raise
                self.assertEqual(proc.returncode, 0)

        with tempfile.TemporaryDirectory() as tmp:
            response = asyncio.run(exchange(Path(tmp).resolve()))
        tools = {x['name']: x for x in response['result']['tools']}
        self.assertEqual(len(tools), 30)
        schema = tools['search']['inputSchema']
        self.assertEqual(schema['required'], ['query'])
        self.assertEqual({key: prop['default'] for key, prop in schema['properties'].items()
                          if 'default' in prop}, dict(limit=5, scope='', text_only=False,
                                                    check_image=True, batch_rank=False, refresh=False))
        for name in ('memory_save','memory_update','memory_delete','memory_get','memory_list','recall'):
            hints = tools[name]['annotations']
            self.assertEqual(hints['readOnlyHint'], name in ('memory_get','memory_list','recall'))
            self.assertEqual(hints['destructiveHint'], name in ('memory_update','memory_delete'))
            self.assertFalse(hints['openWorldHint'])

    def test_release_selection_matches_archive_and_excludes_data(self):
        import updater
        inventory = {p.relative_to(ROOT).as_posix() for folder in ('', 'console', 'scripts')
                     for p in (ROOT / folder).iterdir() if p.is_file() and p.suffix != '.pyc'}
        inventory.update(release_files.INSTALL_ONLY)
        private = {'Documents/user.py', 'Background/private.json', 'runtime/local.py',
                   'Archive/cache.sqlite', 'console/../bad.js', 'tests/test_contracts.py'}
        selected = set(release_files.installation_files(inventory | private))
        self.assertFalse(private & selected)
        self.assertTrue(all((ROOT / name).is_file() for name in selected))
        for name in inventory:
            if (name.endswith('.py') and '/' not in name) or name.startswith('console/'):
                self.assertIn(name, release_files.CURRENT, name)
        for name in release_files.CURRENT:
            with self.assertRaises(ValueError):
                release_files.installation_files(inventory - {name})
        for name in inventory:
            if name.endswith('.py') or name.startswith('console/'):
                self.assertIn(name, selected)
        from installer.build import stage_program
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            stage_program(dest, inventory | private)
            self.assertEqual({p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file()}, selected)
        payload = io.BytesIO()
        tag = (ROOT / 'VERSION').read_text().strip()
        with zipfile.ZipFile(payload, 'w') as z:
            for name in selected:
                z.writestr(f'AnchorRAG-{tag}/{name}', (ROOT / name).read_bytes())
            for name in private:
                z.writestr(f'AnchorRAG-{tag}/{name}', b'not program content')
        def respond(url, **kwargs):
            response = io.BytesIO(payload.getvalue())
            response.geturl = lambda: url
            return response
        with patch('updater.urllib.request.urlopen', side_effect=respond):
            files = updater.archive(tag)
        self.assertEqual(set(files), selected - release_files.INSTALL_ONLY)
        future = '999999.0.0'
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, 'w') as z:
            for name in release_files.CURRENT - {'retrieval_runtime.py'}:
                z.writestr(f'AnchorRAG-{future}/{name}', future if name == 'VERSION' else '')
        with patch('updater.urllib.request.urlopen', side_effect=respond), self.assertRaises(ValueError):
            updater.archive(future)
