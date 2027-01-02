"""Contracts across retrieval, fact verification, desktop transport and packaging."""
import ast
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import re
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from desktop_actions import Actions, register_documents
from desktop_http import ConsoleServer, STATIC_FILES
from fact_plan import verify
from release_files import CONSOLE_SCRIPTS, CURRENT
from retrieval_evidence import Scope
from retrieval_ranking import Query, Scorer

ROOT = Path(__file__).resolve().parents[1]


class RetrievalTests(unittest.TestCase):
    def test_scope_is_component_based(self):
        scope = Scope.resolve(ROOT, 'course', str)
        self.assertTrue(scope.allows(ROOT / 'course/sub/file'))
        self.assertFalse(scope.allows(ROOT / 'course2/file'))
        with self.assertRaises(ValueError):
            Scope.resolve(ROOT, '..', str)

    def test_lazy_embedding_is_local_to_one_request(self):
        vector = Mock(side_effect=[1, 2])
        scorer = Scorer(vector, Mock(), Mock())
        request = Query('q', 3, True, True, scorer)
        vector.assert_not_called()
        self.assertEqual((request.vector, request.vector), (1, 1))
        self.assertEqual(Query('q', 3, True, True, scorer).vector, 2)

    def test_services_do_not_import_entry_points(self):
        for module in ('retrieval_service', 'retrieval_ranking', 'retrieval_evidence',
                       'fact_plan', 'summary_store', 'desktop_actions', 'desktop_http'):
            tree = ast.parse((ROOT / (module + '.py')).read_text('utf8'))
            imports = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            imports.update(a.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                           for a in node.names)
            self.assertFalse(imports & {'rag', 'control'}, module)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.plans = Mock()
        self.plans.load.return_value = dict(target='a', snapshot='v1')
        self.plans.fingerprint.return_value = 'v1'
        self.plans.invalid_references.return_value = []
        self.source = Mock()
        self.source.collect.return_value = []
        self.review = Mock(return_value=dict(review=[], next_start=None))

    def run_check(self):
        return verify('p', 'body', 1, 3, 'auto', all_batches=True,
                      plans=self.plans, evidence=self.source, reviewer=self.review)

    def test_reader_closes_before_inference(self):
        events = []

        def collect(plan):
            try:
                yield 'source'
            finally:
                events.append('closed')

        def reviewer(*args, **kwargs):
            events.append('review')
            return dict(review=[], next_start=4)

        self.source.collect.side_effect = collect
        self.review.side_effect = reviewer
        self.assertTrue(self.run_check()['blocked'])
        self.assertEqual(events, ['closed', 'review'])
        self.review.assert_called_once_with('body', ['source'], 'v1', 1, 3, 'auto',
                                            all_batches=True, read_picture=self.source.picture)

    def test_invalid_reference_stops_before_reading(self):
        self.plans.invalid_references.return_value = ['unknown']
        self.assertEqual(self.run_check(), dict(blocked=True, invalid_references=['unknown']))
        self.source.collect.assert_not_called()
        self.review.assert_not_called()

    def test_preexisting_change_skips_review(self):
        self.plans.fingerprint.return_value = 'v2'
        with self.assertRaises(ValueError):
            self.run_check()
        self.review.assert_not_called()

    def test_mid_review_change_discards_result(self):
        self.plans.fingerprint.side_effect = ['v1', 'v2']
        with self.assertRaises(ValueError):
            self.run_check()
        self.review.assert_called_once()


class ActionsTests(unittest.TestCase):
    def setUp(self):
        self.events = []

        @contextmanager
        def lock(name):
            self.events.append(name)
            try:
                yield
            finally:
                self.events.append('/' + name)

        self.routes = Actions()
        register_documents(self.routes, lock=lock('main'), import_lock=lock('import'),
                           invalidate=lambda: self.events.append('invalidate'),
                           recycle=Mock(), inventory=Mock(), mkdir=Mock(),
                           catalog=Mock(), source_path=Mock())
        exclusive = patch('documents.exclusive', side_effect=lambda: lock('db'))
        exclusive.start()
        self.addCleanup(exclusive.stop)

    def test_duplicate_and_unknown(self):
        with self.assertRaises(ValueError):
            self.routes.add('documents', Mock())
        with self.assertRaises(ValueError):
            self.routes.dispatch('missing', {})

    def test_cancel_import(self):
        with patch('file_import.choose', return_value=[]), patch('file_import.import_paths') as run:
            self.assertEqual(self.routes.dispatch('chooseImport', {}), {'empty': True})
            run.assert_not_called()
        self.assertEqual(self.events, [])

    def test_failure_invalidates_before_unlock(self):
        with patch('documents.manage', side_effect=OSError), self.assertRaises(OSError):
            self.routes.dispatch('documents', {'op': 'move'})
        self.assertEqual(self.events, ['main', 'import', 'db', 'invalidate', '/db', '/import', '/main'])

    def test_open_skips_write_locks(self):
        with patch('documents.manage', return_value=True):
            self.assertTrue(self.routes.dispatch('documents', {'op': 'open'}))
        self.assertEqual(self.events, [])


class ConsoleTests(unittest.TestCase):
    def test_script_manifest(self):
        folder = ROOT / 'console'
        scripts = re.findall(r'<script src="/([^"]+)"', (folder / 'index.html').read_text('utf8'))
        self.assertCountEqual(scripts, CONSOLE_SCRIPTS)
        self.assertEqual(scripts[-2:], ['layouts.js', 'app.js'])
        for name in scripts:
            self.assertIn(name, STATIC_FILES)
            self.assertIn('console/' + name, CURRENT)
            self.assertTrue((folder / name).is_file())

    def test_commands(self):
        commands = []
        for name in CONSOLE_SCRIPTS:
            source = (ROOT / 'console' / name).read_text('utf8')
            for group in re.findall(r"registerAction\('([^']+)'", source):
                commands.extend(group.split())
        self.assertCountEqual(commands, """
            about assign backupMode backupNow backups cd checkUpdate clearDocs collection create
            deleteFileModal diagnose dismissGuide dmCancel dmCopy dmDelete dmMove docMenu docMore
            docView editFile exportDiagnostics extract feedback fetchModal folder go guideModal
            health history import importHub inbox index installUpdate manual manualImport materialNote
            mcpSetup mediaList memoryWindow model modelWizard moveFileModal new newSubdir open
            openRelease pageBack pageNext pause progress purgeNow purgeRemoved refresh resetAsk
            resetSettings resetStyle restoreCopy resume retryIndex saveConfig saveStyle sections
            shelfFolder styleFor transcript undo updateInfo updateMode videoFrame welcome
        """.split())

    def test_session_and_installation_gate(self):
        dispatch = Mock(return_value={'ok': True})
        with ConsoleServer(assets=ROOT / 'console', dispatch=dispatch, ingest=Mock(),
                           update_snapshot=lambda: {'stage': 'installing'}) as server:
            worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()

            def post(path, key):
                conn = HTTPConnection(server.host, timeout=3)
                try:
                    conn.request('POST', path, '{}', {'Origin': 'http://' + server.host, 'X-Session': key})
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()

            try:
                boot = server.boot
                status, session = post('/session', boot)
                self.assertEqual(status, 200)
                self.assertEqual(post('/session', boot)[0], 403)
                self.assertEqual(post('/documents', session['key'])[0], 400)
                self.assertEqual(post('/pulse', session['key']), (200, {'ok': True}))
                dispatch.assert_called_once_with('pulse', {})
            finally:
                server.shutdown()
                worker.join()
