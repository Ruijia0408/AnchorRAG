"""Isolation, stable page identity, and SQLite publication contracts."""
import ast
from contextlib import closing
import os
import re
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import dbcore
import document_paths
import documents
import file_identity
import index_state
import pages3
import rag
import source
import structure


class Consistency(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(pages3, 'store', self.root))

    def test_discovery_preserves_course_boundary(self):
        folder = self.root / 'A'
        folder.mkdir()
        for filename in ('10.txt', '2.txt', '~$2.txt', 'sound.MP3'):
            (folder / filename).touch()
        (self.root / 'other.txt').touch()
        docs, media = document_paths.discover(self.root, folder, document_paths.MEDIA)
        self.assertEqual(docs, [folder / '2.txt', folder / '10.txt'])
        self.assertEqual(media, [folder / 'sound.MP3'])
        with self.assertRaises(ValueError):
            document_paths.discover(self.root, self.root.parent, ())

    def test_offline_inventory_cannot_imply_deletion(self):
        with self.assertRaises(OSError):
            document_paths.discover(self.root / 'absent', None, document_paths.MEDIA)

    def test_nested_sessions_close_each_cache_once(self):
        second = self.root / 'other'
        second.mkdir()
        with file_identity.fingerprint_session():
            a = file_identity._fingerprint_db(self.root)
            with file_identity.fingerprint_session():
                self.assertIs(a, file_identity._fingerprint_db(self.root))
                b = file_identity._fingerprint_db(second)
                self.assertIsNot(a, b)
            self.assertEqual(a.execute('select 1').fetchone(), (1,))
        for conn in (a, b):
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute('select 1')

    def test_text_uid_and_encoding(self):
        path = self.root / 'sample.TXT'
        path.write_bytes('资料'.encode('gb18030'))
        adapter = pages3.reader(path)
        self.assertFalse(adapter.visual)
        self.assertIsNone(adapter.image)
        self.assertEqual(adapter.length(), 1)
        result = adapter.read(1, None)
        self.assertEqual(result.native, '资料')
        self.assertEqual(result.uid, pages3.sha(b'text' + pages3.packed(['资料', '', False, False])))

    def test_pdf_reader_releases_owned_handle_on_error(self):
        path = self.root / 'sample.pdf'
        with pages3.fitz.open() as doc:
            doc.new_page()
            doc.save(path)
        reader = pages3.reader(path)
        self.assertEqual(reader.length(), 1)
        self.assertEqual(reader.image(1, 240), source.render(path, 1, 240))
        with self.assertRaises(IndexError), reader.open() as doc:
            reader.read(2, doc)
        self.assertTrue(doc.is_closed)

    def test_borrowed_pdf_survives_failure(self):
        path = self.root / 'sample.pdf'
        with pages3.fitz.open() as doc:
            doc.new_page()
            doc.save(path)
        with pages3.index_document(path) as doc, patch.object(structure, 'lookup', return_value=None):
            with self.assertRaises(IndexError):
                pages3.extract(path, 2, document=doc)
            self.assertFalse(doc.is_closed)
            self.assertTrue(pages3.extract(path, 1, document=doc)['visual'])

    @unittest.skipUnless(os.name == 'nt', 'Windows index lock')
    def test_lock_contention_before_schema_or_recovery(self):
        with patch.object(rag, 'BACKGROUND', self.root), patch.object(documents, 'BACKGROUND', self.root), \
                closing(sqlite3.connect(':memory:')) as db:
            with documents.exclusive(), self.assertRaises(InterruptedError):
                rag.sync(db)
            self.assertEqual(db.execute('select count(*) from sqlite_master').fetchone(), (0,))
            with dbcore.index_lock(self.root), self.assertRaises(documents.IndexBusy), documents.exclusive():
                self.fail('unexpected concurrent writer')
            with self.assertRaises(FileNotFoundError), documents.exclusive():
                raise FileNotFoundError('body error')
            with documents.exclusive():
                pass

    def test_reader_sees_generation_and_rows_in_one_snapshot(self):
        path = self.root / 'db.sqlite'
        with dbcore.open_db(path) as writer:
            structure.schema(writer)
            with dbcore.open_db(path, readonly=True) as reader:
                reader.execute('begin')
                old = index_state.generation(reader)
                with writer:
                    writer.execute("insert into vec values('id','text',null)")
                    self.assertEqual(index_state.generation(reader), old)
                self.assertEqual(reader.execute('select count(*) from vec').fetchone(), (0,))
                self.assertEqual(index_state.generation(reader), old)
                reader.commit()
                self.assertNotEqual(index_state.generation(reader), old)
                self.assertEqual(reader.execute('select body from vec').fetchone(), ('text',))

    def test_legacy_index_install_idempotent_and_rollback_safe(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('create table vec(id text primary key,body text,v blob)')
            db.execute("insert into vec values('id','old',null)")
            structure.schema(db)
            version = index_state.generation(db)
            structure.schema(db)
            self.assertEqual(index_state.generation(db), version)
            with self.assertRaises(InterruptedError), db:
                db.execute("update vec set body='temporary'")
                self.assertNotEqual(index_state.generation(db), version)
                raise InterruptedError()
            self.assertEqual(index_state.generation(db), version)
            self.assertEqual(db.execute('select body from vec').fetchone(), ('old',))


class Architecture(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def test_storage_inventory_covers_all_declared_tables_and_indexes(self):
        manual = (self.root / 'OPERATIONS.md').read_text('utf8')
        for path in self.root.glob('*.py'):
            sql = path.read_text('utf8').lower()
            for name in re.findall(r'create table if not exists\s+(\w+)', sql):
                self.assertIn(f'| {name} | {path.stem} |', manual)
            for name in re.findall(r'create index if not exists\s+(\w+)', sql):
                self.assertIn(name, manual)

    def test_no_imports_back_into_document_or_worker_entry_points(self):
        for name in ('document_paths', 'file_identity', 'page_formats', 'device_load',
                     'localvision', 'library3'):
            tree = ast.parse((self.root / (name + '.py')).read_text('utf8'))
            imports = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            imports.update(alias.name for n in ast.walk(tree) if isinstance(n, ast.Import)
                           for alias in n.names)
            forbidden = {'rag', 'idle_index', 'control'}
            if name != 'library3':
                forbidden.update({'source', 'pages3', 'library3'})
            self.assertFalse(imports & forbidden, name)
