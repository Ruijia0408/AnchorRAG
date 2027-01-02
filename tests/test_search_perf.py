"""Search cache boundaries and scoped refresh regression tests."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import index_state

try:
    import rag
    import retrieval_runtime as runtime
    import source
except ImportError:
    rag = None


@unittest.skipIf(rag is None, 'requires retrieval dependencies')
class SearchPerformance(unittest.TestCase):
    def setUp(self):
        for cache in (rag._query_vector, rag._score, rag._batch_scores, source.cached_key):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def fingerprint_fixture(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        docs = root / 'Documents'
        docs.mkdir()
        self.enterContext(patch.multiple(source, docs=docs, cache=root))
        p = docs / 'large.pdf'
        p.write_bytes(b'A' * 131072)
        return p

    @unittest.skipUnless(os.name == 'nt', 'local NTFS cache')
    def test_disk_fingerprint_rechecks_replacement_and_preserved_mtime(self):
        import time
        p = self.fingerprint_fixture()
        first = source.key(p)
        source.cached_key.cache_clear()
        with patch.object(source, 'digest', wraps=source.digest) as read:
            self.assertEqual(source.key(p), first)
            read.assert_not_called()
        t = p.stat().st_mtime_ns
        time.sleep(.02)
        p.write_bytes(b'B' * 131072)
        os.utime(p, ns=(t, t))
        source.cached_key.cache_clear()
        self.assertEqual(source.key(p), source.digest(p))
        other = p.with_name('new.pdf')
        other.write_bytes(b'C' * 131072)
        os.utime(other, ns=(t, t))
        other.replace(p)
        source.cached_key.cache_clear()
        self.assertEqual(source.key(p), source.digest(p))

    @unittest.skipUnless(os.name == 'nt', 'local NTFS cache')
    def test_broken_fingerprints_fall_back_to_content(self):
        p = self.fingerprint_fixture()
        expected = source.key(p)
        db = source.cache / 'fingerprints-v1.sqlite'
        with closing(sqlite3.connect(db)) as c, c:
            c.execute('update fingerprint set digest=?', ('0' * 64,))
        for broken_db in (False, True):
            if broken_db:
                db.write_bytes(b'broken database' * 200)
            source.cached_key.cache_clear()
            with patch.object(source, 'digest', wraps=source.digest) as read:
                self.assertEqual(source.key(p), expected)
                read.assert_called_once_with(p)

    @unittest.skipUnless(os.name == 'nt', 'local NTFS cache')
    def test_writer_and_busy_cache_do_not_override_original(self):
        p = self.fingerprint_fixture()
        expected = source.key(p)
        source.cached_key.cache_clear()
        with p.open('r+b'), patch.object(source, 'digest', wraps=source.digest) as read:
            self.assertEqual(source.key(p), expected)
            read.assert_called_once_with(p)
        with closing(sqlite3.connect(source.cache / 'fingerprints-v1.sqlite')) as c:
            c.execute('begin immediate')
            p.write_bytes(b'z' * 131073)
            source.cached_key.cache_clear()
            self.assertEqual(source.key(p), source.digest(p))
            c.rollback()
        source.cached_key.cache_clear()
        self.assertEqual(source.key(p), source.digest(p))

    def test_untrusted_metadata_and_unstable_content(self):
        p = self.fingerprint_fixture()
        with patch.object(source, 'change_time', return_value=None), \
                patch.object(source, 'digest', wraps=source.digest) as read:
            self.assertEqual(source.key(p), source.key(p))
            self.assertEqual(read.call_count, 2)
        original = source.digest
        def mutate(path):
            h = original(path)
            path.write_bytes(b'changed')
            return h
        with patch.object(source, '_local_identity', return_value=None), \
                patch.object(source, 'digest', side_effect=mutate), self.assertRaises(OSError):
            source.key(p)
        self.assertFalse((source.cache / 'fingerprints-v1.sqlite').exists())

    def test_single_inventory_matches_documents_and_media(self):
        p = self.fingerprint_fixture()
        for name in ('A/2.txt', 'A/10.txt', 'A/m.mp4', 'A/n.srt', '~$tmp.pdf',
                     '00_自动归类/x.txt', '00_自动归类/x.mp4', '~$tmp.wav'):
            file = source.docs / name
            file.parent.mkdir(exist_ok=True)
            file.touch()
        documents, media = source.inventory()
        self.assertEqual(documents, source.files())
        self.assertEqual(documents, [source.docs/'A/2.txt', source.docs/'A/10.txt', p])
        self.assertEqual(media, [source.docs/'A/m.mp4'])

    def test_same_size_in_place_edit_with_preserved_timestamp(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fixed.txt'
            path.write_bytes(b'old')
            old = source.key(path)
            t = path.stat().st_mtime_ns
            time.sleep(0.02)
            path.write_bytes(b'new')
            os.utime(path, ns=(t, t))
            self.assertNotEqual(old, source.key(path))

    def test_scoped_changes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(source, 'docs', Path(tmp)), \
                closing(sqlite3.connect(':memory:')) as db:
            course = Path(tmp) / 'A'
            course.mkdir()
            first = course / '1.txt'
            other = Path(tmp) / 'AB.txt'
            first.write_text('one')
            other.write_text('two')
            (course / '~$draft.txt').touch()
            self.assertEqual(source.files(course), [first])
            self.assertEqual(source.files(first), [first])
            with self.assertRaises(ValueError):
                source.files(course.parent.parent)
            for table in ('stamp', 'source_page'):
                db.execute(f'create table {table}(path,h)')
                db.executemany(f'insert into {table} values(?,?)',
                               [(str(p), source.key(p)) for p in (first, other)])

            def changed():
                return index_state.changed(db, source.files(course), source.key,
                                           lambda p: Path(p).is_relative_to(course))

            other.unlink()
            self.assertFalse(changed())
            self.assertTrue(index_state.changed(db, source.files(), source.key))
            extra = course / 'new.txt'
            extra.touch()
            self.assertTrue(changed())
            extra.unlink()
            first.write_text('different')
            self.assertTrue(changed())
            first.unlink()
            self.assertTrue(changed())

    def test_atomic_replacement_even_with_preserved_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, new = Path(tmp)/'a.txt', Path(tmp)/'b.txt'
            path.write_bytes(b'old')
            new.write_bytes(b'new')
            original = source.key(path)
            stamp = path.stat().st_mtime_ns
            os.utime(new, ns=(stamp, stamp))
            new.replace(path)
            self.assertNotEqual(source.key(path), original)

    def test_cached_scores_do_not_mix_batches_or_queries(self):
        with patch.object(runtime, 'rank_batch', return_value=[1., 2.]) as batch:
            for texts in [('a','b'), ('a','b'), ('b','a'), ('a','c')]:
                self.assertEqual(rag._batch_scores('q', texts), (1., 2.))
            self.assertEqual(batch.call_count, 3)
        with patch.object(runtime, 'encode', return_value=rag.np.array([3.])) as encode:
            for q, body in [('q','a'), ('q','a'), ('q2','a'), ('q','b')]:
                self.assertEqual(rag._score(q, body), 3.)
            self.assertEqual(encode.call_count, 3)

    def test_failure_is_not_cached(self):
        with patch.object(runtime, 'vector', side_effect=[RuntimeError(), 'ok']) as vec:
            with self.assertRaises(RuntimeError):
                rag._query_vector('q')
            self.assertEqual(rag._query_vector('q'), 'ok')
            self.assertEqual(rag._query_vector('q'), 'ok')
            self.assertEqual(vec.call_count, 2)

    def test_scoped_card_search_uses_index_and_preserves_selection(self):
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as tmp, \
                patch.object(rag, 'docs', Path(tmp)), patch.object(source, 'docs', Path(tmp)), \
                patch.object(rag, 'DB_PATH', Path(tmp)/'db'), patch('catalog.docs', Path(tmp)), \
                patch('policy.lookup', return_value={'basis': 'text', 'action': 'text'}), \
                closing(sqlite3.connect(rag.DB_PATH)) as db:
            folder = Path(tmp)/'A_%'
            p = folder/'子目录'/'one.txt'
            p.parent.mkdir(parents=True)
            p.write_text('one')
            name = p.relative_to(tmp).as_posix()
            db.executescript("""
                create table origin(id,path,page,part,h);
                create table vec(id,body,v);
                create table unit(uid,name,h,page,card,checked,alias,reuse);
            """)
            card = '{"points":["one"],"formulas":[],"links":[],"note":"one"}'
            insert = 'insert into unit values(?,?,?,?,?,?,?,?)'
            h = source.key(p)
            db.executemany(insert, [
                ('x', name, h, 1, card, 1, None, 0),
                ('x', str(p.relative_to(tmp)), h, 2, card, 1, None, 1),
                ('x', name, h, 3, card, 0, None, 0),
                ('alias', name, h, 4, card, 1, 2, 0),
                ('old', name, 'stale', 5, card, 1, None, 0),
                ('other', 'A_%2/one.txt', h, 6, card, 1, None, 0),
            ])
            db.commit()

            def search(scope):
                return rag.search_index('one', scope=scope, refresh=False, enhance=False)['knowledge']

            expected = [{'file': str(p.relative_to(tmp)), 'page': 2,
                         'verified': True, 'model_note': 'one one', 'basis': 'text'}]
            self.assertEqual(search(folder.name), expected)  # First search upgrades old databases.
            self.assertEqual(search(name), expected)
            self.assertEqual(search(''), expected)

            # Count SQLite VM work instead of wall time, which varies across CI hosts.
            def steps():
                ticks = []
                db.set_progress_handler(lambda: ticks.append(1), 10)
                try:
                    rows = list(rag._card_rows(db.cursor(), Path(folder.name)))
                    self.assertEqual([r[3] for r in rows], [5, 2, 1, 3])
                finally:
                    db.set_progress_handler(None, 0)
                return len(ticks)

            before = steps()
            db.executemany(insert, ((str(i), 'B/two.txt', h, i, card, 1, None, 0)
                                    for i in range(5000)))
            db.commit()
            self.assertLessEqual(steps(), before + 20)
            with patch.object(rag, '_card_rows', wraps=rag._card_rows) as read_cards:
                self.assertEqual(search(folder.name), expected)
                self.assertEqual(read_cards.call_args.args[1], Path(folder.name))

    def test_repeat_rechecks_original_and_skips_unrelated_scans(self):
        # Match dbcore.location(): Windows runners may expose TEMP via an 8.3 alias.
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as tmp, \
                patch.object(source, 'docs', Path(tmp)), patch.object(rag, 'docs', Path(tmp)), patch.object(rag, 'DB_PATH', Path(tmp)/'db'), \
                patch.object(runtime, 'vector', return_value=rag.np.ones(1, dtype='float32')), \
                patch.object(runtime, 'encode', return_value=rag.np.array([1.])) as encode, \
                patch('policy.lookup', return_value={'basis':'text', 'action':'text'}), \
                patch.object(rag, 'sync', return_value=[]) as sync:
            p = Path(tmp)/'A'/'page.txt'
            p.parent.mkdir()
            p.write_text('one')
            with closing(sqlite3.connect(rag.DB_PATH)) as db:
                db.executescript("""
                    create table origin(id,path,page,part,h);
                    create table vec(id,body,v);
                    create table stamp(path,h,warn);
                    create table source_page(path,h);
                    create table corpus_generation(id,token);
                    insert into corpus_generation values(1,randomblob(16));
                """)
                pair = (str(p), source.key(p))
                db.execute('insert into origin values(1,?,1,1,?)',pair)
                db.execute('insert into stamp values(?,?,?)', (*pair,''))
                db.execute('insert into source_page values(?,?)', pair)
                db.execute('insert into vec values(1,?,?)', ('one',rag.np.ones(1,dtype='float32').tobytes()))
                db.commit()
            self.addCleanup(rag._IDX_CACHE.pop, ('origin',str(p.parent.resolve())), None)
            def search(refresh=None):
                return rag.search_index('one', scope='A', refresh=refresh, enhance=False, text_only=True)
            (Path(tmp)/'unrelated.txt').touch()
            self.assertEqual(search()['hits'][0]['text'], 'one')
            self.assertTrue(search()['hits'])
            sync.assert_not_called()
            self.assertEqual(encode.call_count, 1)
            p.write_text('changed')
            self.assertFalse(search()['hits'])
            sync.assert_called_once()
            p.unlink()
            self.assertFalse(search(False)['hits'])
            search(True)
            self.assertEqual(sync.call_count, 2)
