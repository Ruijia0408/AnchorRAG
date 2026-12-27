"""Exercise the document manager against an isolated library."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import catalog
import documents
import source


class DocumentManager(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.docs = base / 'Documents'
        for name in ['数学/第一章', '复习']:
            (self.docs / name).mkdir(parents=True)
        for module, name, value in [
            (documents, 'DOCS', self.docs),
            (catalog, 'docs', self.docs), (catalog, 'DB', base / 'test.sqlite'),
            (source, 'docs', self.docs),
        ]:
            override = patch.object(module, name, value)
            override.start()
            self.addCleanup(override.stop)
        self.names = ['数学/第一章/笔记.md', '数学/第一章/定义.txt']
        for path in self.names:
            (self.docs / path).write_text('内容', encoding='utf8')

    def do(self, op, **kw):
        return documents.manage(dict(op=op, **kw), self.fail)

    def test_interrupted_move_recovers_notes_and_index_once(self):
        import material_notes
        src = self.docs / self.names[0]
        dst = self.docs / '复习' / src.name
        with catalog.connection() as c:
            c.execute('create table stamp(path text primary key,h text,warn text)')
            c.execute('insert into stamp values(?,?,?)', (str(src), 'hash', ''))
            c.commit()
            material_notes.save(c, src, 'keep', '')
        with patch.object(documents, '_apply_paths', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.do('move', paths=self.names[:1], target='复习')
        self.assertTrue(dst.is_file())
        with catalog.connection() as c:
            documents.recover_moves(c)
            documents.recover_moves(c)
            self.assertEqual(c.execute('select path from stamp').fetchall()[0][0], str(dst))
            self.assertEqual(material_notes.previews(c), {'复习/笔记.md': 'keep'})
            self.assertFalse(c.execute('select * from pending_move').fetchall())

    def test_rollback_does_not_remove_new_contents_of_copy(self):
        dst = self.docs / '复习/第一章'
        def fail(*args, **kwargs):
            (dst / 'external.txt').write_text('external')
            raise OSError('injected')
        with patch.object(documents.material_notes, 'relocate', side_effect=fail):
            with self.assertRaisesRegex(ValueError, '已保留'):
                self.do('copy', paths=['数学/第一章'], target='复习')
        self.assertEqual((dst / 'external.txt').read_text(), 'external')
        self.assertTrue((self.docs / self.names[0]).is_file())

    def test_move_rollback_conflict_preserves_both(self):
        src = self.docs / self.names[0]
        def conflict(*args):
            src.write_bytes(b'new')
            raise OSError('injected')
        with patch.object(documents, '_apply_paths', side_effect=conflict):
            with self.assertRaisesRegex(ValueError, '回退冲突'):
                self.do('move', paths=self.names[:1], target='复习')
        self.assertEqual(src.read_bytes(), b'new')
        self.assertEqual((self.docs / '复习' / src.name).read_text('utf8'), '内容')

    def test_partial_recycle_only_removes_missing_notes(self):
        import material_notes
        with catalog.connection() as c:
            for name in self.names:
                material_notes.save(c, self.docs / name, 'note', '')
                c.commit()
        def cancel(paths):
            paths[0].rename(self.docs.parent / 'recycled')
            raise OSError('cancel')
        token = self.do('preview', paths=self.names)['stamp']
        with self.assertRaisesRegex(OSError, 'cancel'):
            documents.manage(dict(op='delete', paths=self.names, stamp=token), cancel)
        with catalog.connection() as c:
            self.assertEqual(material_notes.previews(c), {self.names[1]: 'note'})

    def test_exclusive_lock_collision_and_release(self):
        with patch.object(documents, 'BACKGROUND', self.docs.parent):
            with documents.exclusive():
                with self.assertRaises(documents.IndexBusy), documents.exclusive():
                    self.fail('second writer acquired lock')
            with documents.exclusive():
                pass

    def test_recycle_detects_changes_and_includes_unlisted_files(self):
        paths = ['数学/第一章']
        stamp = self.do('preview', paths=paths)['stamp']
        extra = self.docs / paths[0] / '附件.bin'
        extra.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.do('delete', paths=paths, stamp=stamp)
        preview = self.do('preview', paths=paths)
        self.assertEqual(preview['count'], 3)
        calls = []
        def recycle(items):
            calls.extend(items)
            for p in items:
                p.rename(self.docs.parent / p.name)
        documents.manage(dict(op='delete', paths=paths, stamp=preview['stamp']), recycle)
        self.assertEqual(calls, [self.docs / paths[0]])
        self.assertFalse(extra.exists())

    def test_batch_conflict_and_failure_rollback(self):
        conflict = self.docs / '复习/定义.txt'
        conflict.write_bytes(b'existing')
        with self.assertRaises(ValueError):
            self.do('move', paths=self.names, target='复习')
        self.assertEqual(conflict.read_bytes(), b'existing')
        conflict.unlink()
        rename = Path.rename

        def fail_second(src, dst):
            if src.name == '定义.txt':
                raise PermissionError('in use')
            return rename(src, dst)

        with patch.object(Path, 'rename', fail_second), self.assertRaises(PermissionError):
            self.do('move', paths=self.names, target='复习')
        self.assertTrue(all((self.docs / n).is_file() for n in self.names))
        self.assertFalse(list((self.docs / '复习').iterdir()))

    def test_nested_paths_and_task_references(self):
        for path in ('', '../Documents', '00_自动归类', '数学/../复习', '数学/.tmp', '数学/第一章/笔记.md:ads'):
            with self.assertRaises(ValueError):
                self.do('preview', paths=[path])
        with self.assertRaises(ValueError):
            self.do('move', paths=['数学'], target='数学/第一章')
        with catalog.connection() as c:
            c.execute('create table unit(name text)')
            c.execute('insert into unit values(?)', (str(Path(self.names[0])),))
        self.assertEqual(self.do('preview', paths=['数学'])['references'], 1)
        self.do('copy', paths=['数学/第一章'], target='复习')
        self.assertTrue((self.docs / '复习/第一章/定义.txt').is_file())
        self.do('rename', paths=['数学'], name='数学2')
        with catalog.connection() as c:
            name = c.execute('select name from unit').fetchone()[0]
            self.assertEqual(name, str(Path('数学2/第一章/笔记.md')))
            self.assertTrue((self.docs / name).is_file())

    def test_media_moves_with_subtitles(self):
        for ext in ['.mp4', '.srt']:
            (self.docs / ('数学/课程' + ext)).write_bytes(b'sample')
        self.do('rename', paths=['数学/课程.mp4'], name='课堂')
        self.assertTrue((self.docs / '数学/课堂.srt').is_file())
        (self.docs / '数学/课堂.mp3').touch()
        with self.assertRaisesRegex(ValueError, '共用字幕'):
            self.do('move', paths=['数学/课堂.mp4'], target='复习')

    def test_rename_reports_final_extension(self):
        result = self.do('rename', paths=self.names[:1], name='新标题')
        self.assertEqual(result['destination'], '数学/第一章/新标题.md')
        self.assertTrue((self.docs / result['destination']).exists())

    def test_undo_multi_folder_move_and_collision(self):
        second = self.docs / '数学/定义.txt'
        (self.docs / self.names[1]).rename(second)
        paths = [self.names[0], '数学/定义.txt']
        token = self.do('move', paths=paths, target='复习', newFolder='考前')['undo']
        second.write_text('new', encoding='utf8')
        with self.assertRaises(ValueError):
            self.do('undoMove', token=token)
        self.assertEqual(second.read_text('utf8'), 'new')
        second.unlink()
        self.do('undoMove', token=token)
        self.assertTrue(all((self.docs / path).exists() for path in paths))
        with self.assertRaises(ValueError):
            self.do('undoMove', token=token)

    def test_changed_file_and_nested_target(self):
        with self.assertRaises(ValueError):
            self.do('move', paths=['数学'], target='数学', newFolder='子目录')
        result = self.do('rename', paths=self.names[:1], name='更名')
        (self.docs / result['destination']).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '资料已变化'):
            self.do('undoMove', token=result['undo'])

    def test_large_selection(self):
        names = ['复习/%d.md' % i for i in range(505)]
        for name in names:
            (self.docs / name).touch()
        self.assertEqual(self.do('preview', paths=names)['count'], len(names))
