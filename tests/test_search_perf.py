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
    import source
except ImportError:
    rag = None


@unittest.skipIf(rag is None, 'requires retrieval dependencies')
class SearchPerformance(unittest.TestCase):
    def setUp(self):
        for cache in (rag._query_vector, rag._score, rag._batch_scores, source.cached_key):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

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
        with patch.object(rag, 'rank_batch', return_value=[1., 2.]) as batch:
            for texts in [('a','b'), ('a','b'), ('b','a'), ('a','c')]:
                self.assertEqual(rag._batch_scores('q', texts), (1., 2.))
            self.assertEqual(batch.call_count, 3)
        with patch.object(rag, 'encode', return_value=rag.np.array([3.])) as encode:
            for q, body in [('q','a'), ('q','a'), ('q2','a'), ('q','b')]:
                self.assertEqual(rag._score(q, body), 3.)
            self.assertEqual(encode.call_count, 3)

    def test_failure_is_not_cached(self):
        with patch.object(rag, 'vector', side_effect=[RuntimeError(), 'ok']) as vec:
            with self.assertRaises(RuntimeError):
                rag._query_vector('q')
            self.assertEqual(rag._query_vector('q'), 'ok')
            self.assertEqual(rag._query_vector('q'), 'ok')
            self.assertEqual(vec.call_count, 2)

    def test_repeat_rechecks_original_and_skips_unrelated_scans(self):
        # Match dbcore.location(): Windows runners may expose TEMP via an 8.3 alias.
        with tempfile.TemporaryDirectory(dir=Path(tempfile.gettempdir()).resolve()) as tmp, \
                patch.object(source, 'docs', Path(tmp)), patch.object(rag, 'docs', Path(tmp)), patch.object(rag, 'DB_PATH', Path(tmp)/'db'), \
                patch.object(rag, 'vector', return_value=rag.np.ones(1, dtype='float32')), \
                patch.object(rag, 'encode', return_value=rag.np.array([1.])) as encode, \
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
