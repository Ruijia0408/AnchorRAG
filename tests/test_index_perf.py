"""Regression checks for batch intake, per-file publication and resumable encoding."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

try:
    import rag
    import pages3
    import source
    import structure
    import file_import
    import catalog
    import dbcore
    import documents
except ImportError:
    rag = None


@unittest.skipIf(rag is None, 'requires local retrieval dependencies')
class IndexPerformance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.docs = self.root / 'data' / 'Documents'
        self.folder = self.docs / 'course'
        self.folder.mkdir(parents=True)
        for module, attrs in (
            (rag, dict(docs=self.docs)),
            (dbcore, dict(DATA=self.docs.parent, DOCS=self.docs)),
            (documents, dict(DOCS=self.docs)),
            (source, dict(docs=self.docs)),
            (pages3, dict(store=self.root)),
            (catalog, dict(docs=self.docs, DB=self.root / 'catalog.db')),
        ):
            change = patch.multiple(module, **attrs)
            change.start()
            self.addCleanup(change.stop)

    def test_shared_connection_commits_each_file_before_move(self):
        paths = [self.root / name for name in ('one.txt', 'two.txt', 'three.txt')]
        for path in paths:
            path.write_text(path.name)
        record = catalog.record

        def fail_second(conn, *args):
            result = record(conn, *args)
            if 'two.txt' in args[0]:
                raise OSError('injected')
            return result

        with patch.object(catalog, 'record', side_effect=fail_second), \
                patch.object(catalog, 'connection', wraps=catalog.connection) as connection:
            result = file_import.import_paths(paths, 'course', True)
            self.assertEqual(connection.call_count, 1)
        self.assertEqual(result['count'], 2)
        self.assertEqual([p.exists() for p in paths], [False, True, False])
        with catalog.connection() as conn:
            self.assertEqual(conn.execute('select count(*) from intake').fetchone()[0], 2)

    def test_text_split_matches_original_offsets(self):
        p = self.folder / 'notes.txt'
        text = ('a'*1799 + '。' + 'b'*1700 + '\n' + 'c'*4001)*5
        p.write_text(text, encoding='utf8')
        expected = []
        while len(text) > 3500:
            pos = max(text.rfind('\n',1800,3500), text.rfind('。',1800,3500))
            end = pos+1 if pos >= 0 else 3500
            expected.append(text[:end])
            text = text[end:]
        self.assertEqual(pages3.split_text(p), expected + [text])

    def test_change_during_index_never_publishes_old_evidence(self):
        p = self.folder / 'notes.txt'
        p.write_bytes(b'original')
        def mutate(*args):
            p.write_bytes(b'new text')
            return rag.np.ones(2)
        with closing(sqlite3.connect(':memory:')) as conn, \
                patch.object(catalog, 'reconcile'), patch.object(rag, 'vector', side_effect=mutate):
            self.assertTrue(rag._sync(conn, None))
            for table in ('stamp', 'source_page', 'origin'):
                self.assertFalse(conn.execute(f'select 1 from {table}').fetchone())
            with patch.object(rag, 'vector', return_value=rag.np.ones(2)):
                self.assertEqual(rag._sync(conn, None), [])
            self.assertEqual(conn.execute('select h from stamp').fetchone()[0], source.digest(p))

    def test_interruption_reuses_completed_vectors_without_partial_publication(self):
        p = self.folder / 'notes.txt'
        p.write_text('A'*420+'B'*420+'C'*420+'D'*300)
        with closing(sqlite3.connect(':memory:')) as conn, \
                patch.object(catalog, 'reconcile'), patch.object(rag, 'vector') as vec:
            vec.return_value = rag.np.ones(2)
            def gate(*args):
                if vec.call_count == 2:
                    raise InterruptedError()
            with self.assertRaises(InterruptedError):
                rag._sync(conn, gate)
            self.assertEqual(conn.execute('select count(*) from vec').fetchone()[0], 2)
            for table in ('stamp', 'source_page', 'origin'):
                self.assertFalse(conn.execute(f'select 1 from {table}').fetchone())
            self.assertEqual(rag._sync(conn, None), [])
            self.assertEqual(vec.call_count, 4)
            self.assertEqual(conn.execute('select count(*) from origin').fetchone()[0], 4)
            self.assertEqual(rag._sync(conn, None), [])
            self.assertEqual(vec.call_count, 4)

    def test_repeated_pdf_pages_have_one_vector_and_all_references(self):
        p = self.folder / 'course.pdf'
        with pages3.fitz.open() as pdf:
            for _ in range(20):
                pdf.new_page().insert_text((40,60), 'Repeated passage about planetary motion.')
            pdf.save(p)
        with closing(sqlite3.connect(':memory:')) as conn, \
                patch.object(catalog, 'reconcile'), patch.object(rag, 'vector', return_value=rag.np.ones(2)) as vec, \
                patch.object(pages3.fitz, 'open', wraps=pages3.fitz.open) as opened:
            self.assertEqual(rag._sync(conn, None), [])
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(vec.call_count, 1)
            self.assertEqual(conn.execute('select count(distinct page) from origin').fetchone()[0],20)
        p.unlink()
