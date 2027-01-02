"""Bounded caches and Windows notification/lock behavior."""
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch, Mock

try:
    import rag
    import retrieval_runtime as runtime
    import structure
    import vision_session as vs
except ImportError:
    rag = None


@unittest.skipIf(rag is None, 'requires retrieval dependencies')
class ResourceTests(unittest.TestCase):
    def test_progress_keeps_task_clock_and_resets_file_details(self):
        import idle_index as idle
        current = {}
        progress = idle.Progress(current)
        path = idle.DOCS / 'course' / 'sample.pdf'
        progress.pages = 96
        progress.step = '提取页面'
        progress('建立文档索引', path, 1, 2, 8)
        self.assertEqual(current['file'], str(path.relative_to(idle.DOCS)))
        self.assertEqual((current['current'], current['total'], current['page'], current['pages']), (1, 2, 8, 96))
        initial = current.copy()
        progress('建立文档索引', path, 1, 2, 8)
        self.assertEqual(current, initial)
        progress.stage('独立复查')
        self.assertEqual(current['started'], initial['started'])
        self.assertEqual((current['page'], current['pages'], current['file'], current['step']), (0, 0, '', ''))

    def test_idle_progress_throttles_writes_but_reports_new_stage(self):
        import idle_index as idle
        path = idle.DOCS / 'clip.mp4'
        with patch.object(idle, 'status') as write, patch.object(idle.time, 'monotonic', return_value=12):
            report = idle.Progress()
            report.stage('筛选关键帧')
            report('筛选关键帧', path, 1, 90, 1)
            report('筛选关键帧', path, 2, 90, 1)
            self.assertEqual(write.call_count, 2)
            report('识别视频画面', path, 1, 6, 1)
            self.assertEqual(write.call_args.kwargs['total'], 6)
            self.assertEqual(write.call_args.kwargs['phase'], '识别视频画面')

    def test_brief_pulse_omits_inventory_and_copies_state(self):
        import control
        with patch.object(control, 'inventory', side_effect=AssertionError('unnecessary scan')), \
                patch.object(control, 'manual', {'running': True, 'page': 3}):
            result = control.dispatch('pulse', {'brief': True})
            control.manual['page'] = 4
            self.assertEqual(result['manual']['page'], 3)
            self.assertTrue(result['monitor']['busy'])
            self.assertNotIn('visual', result)

    def test_lru_and_memory_budget(self):
        with closing(sqlite3.connect(':memory:')) as db, patch.object(runtime, '_IDX_CACHE', {}):
            structure.schema(db)
            data = rag.np.arange(4, dtype='float32')
            db.execute("insert into vec values('id','test',?)", (data.tobytes(),))

            def load(scope):
                return rag._cached_corpus(db,'origin',scope,'select * from vec')

            rows, matrix, bm = load('A')
            self.assertIsNone(rows[0][2])
            rag.np.testing.assert_array_equal(matrix[0], data)
            size = runtime._IDX_CACHE['origin','A'][4]
            with patch.object(runtime,'_CORPUS_BUDGET',size*2):
                load('B')
                self.assertIs(load('A')[2], bm)
                load('C')
                self.assertEqual(list(runtime._IDX_CACHE), [('origin','A'), ('origin','C')])
            with patch.object(runtime,'_CORPUS_BUDGET',1):
                self.assertEqual(load('D')[0],rows)
                self.assertNotIn(('origin','D'),runtime._IDX_CACHE)

    def test_idle_release_after_last_reader_only(self):
        done = threading.Event()
        with patch.object(runtime,'_IDLE_SECONDS',0.05), patch.object(runtime,'model') as model, \
                patch.object(runtime,'_IDX_CACHE',{'x':'test'}):
            model.cache_clear.side_effect = done.set
            @rag._managed
            def inner():
                pass
            @rag._managed
            def outer():
                inner()
                rag._release_idle()
                self.assertFalse(done.wait(0.09))
            outer()
            self.assertTrue(done.wait(2))
            self.assertFalse(runtime._IDX_CACHE)

    @unittest.skipUnless(sys.platform=='win32','Windows only')
    def test_qa_lock_is_exclusive_and_released_on_error(self):
        import msvcrt
        vs.shutdown()
        with tempfile.TemporaryDirectory() as tmp, patch.object(vs,'BACKGROUND',Path(tmp)), \
                patch.object(vs.localvision,'qa_model',return_value='9B'), \
                patch.object(vs.localvision,'Batch',return_value=Mock()):
            lock = Path(tmp)/'qa-server.lock'
            with self.assertRaisesRegex(RuntimeError,'failed'):
                with vs.session():
                    with lock.open('r+b') as f, self.assertRaises(OSError):
                        msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
                    raise RuntimeError('failed')
            with lock.open('r+b') as f:
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)

    @unittest.skipUnless(sys.platform=='win32','Windows only')
    def test_index_fingerprint_preserves_legacy_and_detects_replacement(self):
        import idle_index
        import os
        with tempfile.TemporaryDirectory() as tmp, patch.object(idle_index, 'DOCS', Path(tmp).resolve()):
            p = idle_index.DOCS / 'sample.md'
            p.write_bytes(b'one')
            st = p.stat().st_mtime_ns
            old = idle_index.fingerprint(legacy=True)
            new = idle_index.fingerprint()
            other = p.with_suffix('.part')
            other.write_bytes(b'two')
            os.utime(other, ns=(st, st))
            other.replace(p)
            self.assertEqual(old, idle_index.fingerprint(legacy=True))
            self.assertNotEqual(new, idle_index.fingerprint())

    def test_cleanup_keeps_full_read_evidence_and_obeys_index_lock(self):
        import catalog
        import control
        import documents
        import source
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            docs = root / 'Documents'
            docs.mkdir()
            db = root / 'test.sqlite'
            keep = root / ('a' * 64 + '.pdf')
            orphan = root / ('b' * 64 + '.pdf')
            for item in (keep, orphan):
                item.write_bytes(b'cache')
            with closing(sqlite3.connect(db)) as c:
                catalog.schema(c)
                structure.schema(c)
                c.execute('create table unit(uid,h)')
                c.execute("insert into unit values('keep', ?)", (keep.stem,))
                c.executemany('insert into evidence values (?,?)', [('keep', b'x'), ('orphan', b'x')])
                c.commit()
            with patch.object(control, 'DB_PATH', db), patch.object(documents, 'BACKGROUND', root), \
                    patch.multiple(source, docs=docs, cache=root), patch.object(catalog, 'docs', docs):
                with documents.exclusive(), self.assertRaises(documents.IndexBusy):
                    control.purge_removed()
                self.assertTrue(orphan.exists())
                control.purge_removed()
                self.assertTrue(keep.exists())
                self.assertFalse(orphan.exists())
                with closing(sqlite3.connect(db)) as c:
                    self.assertEqual(c.execute('select uid from evidence').fetchall(), [('keep',)])

    def test_recursive_watch_and_periodic_rescan(self):
        import control as c
        import source
        with tempfile.TemporaryDirectory() as tmp, patch.object(c,'DOC',Path(tmp)), \
                patch.object(source,'docs',Path(tmp)), patch.object(c,'snapshots',{}), \
                patch.object(source,'files',wraps=source.files) as scan:
            try:
                d = Path(tmp)/'course'
                d.mkdir()
                self.assertEqual(c.inventory(),{})
                c.snapshots['time'] -= 12
                c.inventory()
                self.assertEqual(scan.call_count,1)
                before = c.stamp()
                p = d/'new.txt'
                p.write_text('abc')
                self.assertNotEqual(before,c.stamp())
                self.assertEqual(len(c.inventory()),1)
                p.write_text('abcdef')
                self.assertEqual(next(iter(c.inventory().values()))['size'],6)
                p.unlink()
                self.assertEqual(c.inventory(),{})
                n = scan.call_count
                c._watch_started -= 121
                c.inventory()
                self.assertEqual(scan.call_count,n+1)
            finally:
                c._close_watch()

    def test_busy_vision_preserves_unavailable_fallback(self):
        vs.shutdown()
        with patch.object(vs.localvision,'qa_model',return_value='9B'), \
                patch.object(vs,'_claim',side_effect=TimeoutError), \
                patch.object(vs.localvision,'Batch') as make:
            with vs.session() as batch:
                self.assertIsNone(batch)
            make.assert_not_called()
