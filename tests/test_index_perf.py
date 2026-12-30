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

    def test_sync_one_walk_and_failed_scan_preserves_index(self):
        (self.folder / 'lecture.txt').write_text('lecture 1')
        clip = self.folder / 'lecture.wav'
        clip.write_bytes(b'sample')
        info = dict(audio=[{}], subtitles=[], seconds=1, kind='audio')
        walk = Path.walk
        with closing(sqlite3.connect(':memory:')) as conn, \
                patch.object(rag, 'BACKGROUND', self.root / 'Background'), \
                patch.object(catalog.media_v1, 'probe', return_value=info), \
                patch.object(rag, 'vector', return_value=rag.np.ones(2)), \
                patch.object(Path, 'walk', autospec=True, side_effect=walk) as scan, \
                patch.object(Path, 'rglob', side_effect=AssertionError('extra traversal')):
            self.assertEqual(rag.sync(conn), [])
            scan.assert_called_once()
            self.assertEqual(conn.execute('select path from media_slot').fetchone(), (str(clip),))
            def fail(root, *, on_error):
                yield self.folder, [], []
                on_error(PermissionError('incomplete'))
            scan.side_effect = fail
            with self.assertRaises(PermissionError):
                rag.sync(conn)
            for table in ('origin', 'source_page', 'stamp', 'media_slot'):
                self.assertEqual(conn.execute(f'select count(*) from {table}').fetchone()[0], 1)

    def _scoped_db(self):
        self.enterContext(patch.multiple(rag, docs=self.docs, BACKGROUND=self.root/'Background',
                                         DB_PATH=self.root/'db.sqlite'))
        self.enterContext(patch.object(rag, 'vector', return_value=rag.np.ones(2, dtype='float32')))
        return self.enterContext(closing(sqlite3.connect(rag.DB_PATH)))

    def test_scoped_add_and_edit_leave_sibling_untouched(self):
        db = self._scoped_db()
        a = self.folder/'a.txt'
        sibling = self.docs/'course2'/'b.txt'
        sibling.parent.mkdir()
        a.write_text('first')
        sibling.write_text('other')
        with patch.object(source, 'inventory', side_effect=AssertionError('full scan')):
            self.assertEqual(rag.sync(db, folder=self.folder), [])
            self.assertEqual(db.execute('select path from stamp').fetchall(), [(str(a),)])
            self.assertEqual(rag.sync(db, folder=sibling), [])
            sibling.write_text('unrelated change')
            a.write_text('second')
            self.assertEqual(rag.sync(db, folder=a), [])
            self.assertEqual(db.execute('select body from vec join origin using(id) where path=?',
                                        (str(sibling),)).fetchone(), ('other',))
            self.assertEqual(db.execute('select h from stamp where path=?', (str(a),)).fetchone(),
                             (source.digest(a),))
            self.assertFalse(db.execute("select 1 from vec where body='first'").fetchone())
            self.assertEqual(db.execute('select count(*) from evidence').fetchone()[0], 2)
        self.assertEqual(rag.sync(db), [])
        self.assertEqual(db.execute('select count(*) from vec').fetchone()[0], 2)

    def test_scoped_cleanup_respects_shared_pages_and_study_units(self):
        db = self._scoped_db()
        first = self.folder/'first.txt'
        other = self.folder/'other.txt'
        for path in (first, other):
            path.write_text('shared passage')
        self.assertEqual(rag.sync(db), [])
        uid = db.execute('select uid from source_page').fetchone()[0]
        first.write_text('different passage')
        self.assertEqual(rag.sync(db, folder=first), [])
        self.assertEqual(structure.evidence(db, uid)['text'], 'shared passage')
        self.assertTrue(db.execute("select 1 from vec where body='shared passage'").fetchone())
        db.execute('create table unit(uid)')
        db.execute('insert into unit values(?)', (uid,))
        db.commit()
        other.write_text('another passage')
        self.assertEqual(rag.sync(db, folder=other), [])
        self.assertEqual(structure.evidence(db, uid)['text'], 'shared passage')
        self.assertFalse(db.execute("select 1 from vec where body='shared passage'").fetchone())

    def test_external_course_move_preserves_note_and_delete_reconciles(self):
        import material_notes
        db = self._scoped_db()
        old = self.folder/'old.txt'
        old.write_text('same document')
        new = self.docs/'other'/'new.txt'
        new.parent.mkdir()
        self.assertEqual(rag.sync(db), [])
        material_notes.save(db, old, 'important', '')
        db.commit()
        old.rename(new)
        with patch.object(source, 'inventory', wraps=source.inventory) as full:
            self.assertEqual(rag.sync(db, folder=new.parent), [])
            self.assertEqual(material_notes.previews(db), {'other/new.txt': 'important'})
            self.assertEqual(db.execute('select path from stamp').fetchall(), [(str(new),)])
            new.unlink()
            self.assertEqual(rag.sync(db, folder=new.parent), [])
            self.assertFalse(db.execute('select 1 from origin').fetchall())
            self.assertEqual(full.call_count, 2)

    def test_busy_search_skips_invalid_duplicates_and_uses_relative_sources(self):
        db = self._scoped_db()
        paths = [self.folder/f'{i}.txt' for i in range(6)]
        for path in paths:
            path.write_text('needle temperature')
        self.assertEqual(rag.sync(db), [])
        for path in paths[:4]:
            path.unlink()
        with patch.object(rag, 'sync', side_effect=InterruptedError), \
                patch.object(rag, '_query_vector', return_value=rag.np.ones(2)), \
                patch.object(rag, '_score', return_value=1.), \
                patch('policy.lookup', return_value={'basis':'text', 'action':'text'}):
            result = rag.search_index('needle', scope='course', refresh=None, text_only=True, enhance=False)
        hit = result['hits'][0]
        self.assertEqual(hit['file'], str(paths[4].relative_to(self.docs)))
        self.assertEqual(hit['also'], [(str(paths[5].relative_to(self.docs)), 1, 1)])

    def test_pdf_fingerprint_matches_original_png_pipeline(self):
        import io
        path = self.folder / 'rotated.pdf'
        with pages3.fitz.open() as doc:
            page = doc.new_page(width=311, height=457)
            page.draw_rect((20, 30, 190, 120), fill=(0.15, 0.4, 0.8), fill_opacity=0.45)
            page.insert_text((40, 60), 'x = 2.50 + 12')
            page.add_text_annot((30, 100), 'check units')
            page.set_rotation(90)
            doc.save(path)
        with patch.object(structure, 'lookup', return_value=None), pages3.index_document(path) as doc:
            page = doc[0]
            with pages3.Image.open(io.BytesIO(source.render_page_obj(page, 1800))) as image:
                gray = pages3.np.asarray(image.convert('L').resize((32, 32)), dtype='float32')
            freq = pages3.cv2.dct(gray)[:8, :8]
            expected = pages3.np.packbits(freq > pages3.np.median(freq)).tobytes().hex()
            actual = pages3.extract(path, 1, document=doc)
            self.assertEqual(actual['ph'], expected)
            self.assertIn('check units', actual['extra'])
            self.assertFalse(doc.is_closed)
            page.add_text_annot((50, 130), 'changed')
            edited = self.folder / 'edited.pdf'
            doc.save(edited)
            self.assertNotEqual(pages3.extract(edited, 1)['uid'], actual['uid'])

    def test_pdf_skip_unneeded_renders_and_reuse_base(self):
        path = self.folder / 'slides.pdf'
        with pages3.fitz.open() as doc:
            doc.new_page().insert_text((30, 50), 'Short')
            doc.new_page()
            doc.save(path)
        with patch.object(structure, 'lookup', return_value=None), \
                patch.object(pages3, '_page_hash', wraps=pages3._page_hash) as fingerprint, \
                patch.object(pages3, 'render_page_obj', wraps=source.render_page_obj) as png:
            self.assertEqual(pages3.extract(path, 1)['ph'], '')
            fingerprint.assert_not_called()
            blank = pages3.extract(path, 2)
            self.assertTrue(blank['ph'])
            fingerprint.assert_called_once()
            self.assertEqual(pages3.extract(path, 2), blank)
            self.assertEqual(png.call_count, 2)
            with pages3.fitz.open(path) as doc:
                doc[0].insert_text((30, 90), 'new')
                other = self.folder / 'other.pdf'
                doc.save(other)
            self.assertEqual(pages3.extract(other, 2), blank)
            fingerprint.assert_called_once()
            self.assertEqual([c.args[1] for c in png.call_args_list], [2600] * 3)

    def test_rebuild_broken_disk_cache(self):
        path = self.folder / 'title.pdf'
        with pages3.fitz.open() as doc:
            doc.new_page().insert_text((30, 50), 'Long enough to use native text.')
            doc.save(path)
        with patch.object(structure, 'lookup', return_value=None):
            obj = pages3.extract(path, 1)
            meta = next(self.root.glob('*.r3'))
            base = next(self.root.glob('*.base'))
            meta.write_bytes(b'\xff')
            self.assertEqual(pages3.extract(path, 1), obj)
            self.assertEqual(meta.read_text(), obj['uid'])
            for data in (b'{', b'{}', pages3.packed(dict(obj, uid='wrong'))):
                base.write_bytes(data)
                self.assertEqual(pages3.extract(path, 1), obj)
                self.assertEqual(base.read_bytes(), pages3.packed(obj))

    def test_failed_fingerprint_does_not_publish_partial_cache(self):
        path = self.folder / 'retry.pdf'
        with pages3.fitz.open() as doc:
            doc.new_page()
            doc.save(path)
        with patch.object(structure, 'lookup', return_value=None):
            with patch.object(pages3, 'render_pixmap', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    pages3.extract(path, 1)
            self.assertFalse(list(self.root.glob('*.base')))
            self.assertFalse(list(self.root.glob('*.r3')))
            result = pages3.extract(path, 1)
            self.assertTrue(result['ph'])
            self.assertEqual(pages3.extract(path, 1), result)

    def test_standalone_image_keeps_original_fingerprint(self):
        path = self.folder / 'sample.png'
        with pages3.Image.new('RGB', (240, 180), 'white') as image:
            image.paste('navy', (12, 45, 200, 160))
            expected = pages3._perceptual_hash(image)
            image.save(path)
        with patch.object(structure, 'lookup', return_value=None):
            self.assertEqual(pages3.extract(path, 1)['ph'], expected)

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
                patch.object(pages3.fitz, 'open', wraps=pages3.fitz.open) as opened, \
                patch.object(structure.zlib, 'compress', wraps=structure.zlib.compress) as compress:
            self.assertEqual(rag._sync(conn, None), [])
            self.assertEqual(compress.call_count, 1)
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(vec.call_count, 1)
            self.assertEqual(conn.execute('select count(distinct page) from origin').fetchone()[0],20)
        p.unlink()
