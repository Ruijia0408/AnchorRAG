"""Exercise material annotations and file intake without touching the user's library."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import catalog
import dbcore
import documents
import file_import
import material_notes
import source


class MaterialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        data = self.root / 'data'
        self.docs = data / 'Documents'
        self.folder = self.docs / 'course'
        self.folder.mkdir(parents=True)
        (self.docs / 'other').mkdir()
        for module, attrs in [
            (dbcore, dict(DATA=data, DOCS=self.docs)),
            (catalog, dict(docs=self.docs, DB=data / 'knowledge.sqlite')),
            (source, dict(docs=self.docs)),
            (documents, dict(DOCS=self.docs)),
        ]:
            change = patch.multiple(module, **attrs)
            change.start()
            self.addCleanup(change.stop)

    def note(self, path, text, previous=''):
        with catalog.connection() as c:
            material_notes.save(c, path, text, previous)

    def test_parallel_copy_verifies_both_and_keeps_source_on_mismatch(self):
        src = self.root / 'import.txt'
        src.write_bytes(b'original')
        dst = self.folder / src.name
        original = source.digest
        def mismatch(p):
            return original(p) if p == src else '0' * 64
        with patch.object(file_import, '_PARALLEL_BYTES', 1):
            with patch.object(source, 'digest', side_effect=mismatch) as reads:
                result = file_import.import_paths([src], 'course', True)
                self.assertTrue(result['errors'])
                self.assertEqual(reads.call_count, 2)
                self.assertEqual(src.read_bytes(), b'original')
                self.assertFalse(list(self.folder.iterdir()))
            file_import.transfer(src, dst, False)
            self.assertEqual(src.read_bytes(), dst.read_bytes())

    def test_destination_changed_before_source_removal(self):
        src = self.root / 'a.txt'
        src.write_bytes(b'keep')
        dst = self.folder / src.name
        finish = file_import._finish_move
        def replace(*args):
            dst.write_bytes(b'edit')
            finish(*args)
        with patch.object(file_import, '_finish_move', side_effect=replace):
            result = file_import.import_paths([src], 'course', True)
        self.assertTrue(result['errors'])
        self.assertEqual(src.read_bytes(), b'keep')
        self.assertEqual(dst.read_bytes(), b'edit')

    def test_flush_failure_preserves_original(self):
        src = self.root / 'b.txt'
        src.write_bytes(b'keep')
        with patch.object(file_import.os, 'fsync', side_effect=OSError('disk full')):
            result = file_import.import_paths([src], 'course', True)
        self.assertTrue(result['errors'])
        self.assertEqual(src.read_bytes(), b'keep')
        self.assertFalse(list(self.folder.iterdir()))

    def test_same_size_media_change_detaches_previous_transcript(self):
        import media_v1
        import os
        import time
        p = self.folder / 'sample.mp4'
        p.write_bytes(b'old')
        t = p.stat().st_mtime_ns
        info = dict(kind='视频', seconds=1, audio=[1], subtitles=[])
        with catalog.connection() as c, patch.object(media_v1, 'probe', return_value=info):
            media_v1.register(c, p)
            c.execute("update media_slot set state='done',transcript='old'")
            time.sleep(0.02)
            p.write_bytes(b'new')
            os.utime(p, ns=(t, t))
            media_v1.register(c, p)
            row = c.execute('select h,transcript,state from media_info join media_slot using(path)').fetchone()
            self.assertEqual(tuple(row), (source.digest(p), None, 'pending'))

    def test_duplicate_files_do_not_inherit_ambiguous_notes(self):
        old = self.folder / 'was.md'
        old.write_text('same')
        self.note(old, 'specific')
        with catalog.connection() as c:
            c.execute('create table stamp(path text primary key,h text,warn text)')
            c.execute('insert into stamp values(?,?,?)', (str(old), source.key(old), ''))
            c.commit()
            old.rename(self.folder / 'first.md')
            (self.folder / 'second.md').write_text('same')
            with patch('structure.prune'):
                catalog.reconcile(c)
            self.assertEqual(material_notes.previews(c), {'course/was.md': 'specific'})

    def test_download_name_race_keeps_other_file(self):
        import media_fetch
        from unittest.mock import MagicMock
        module = MagicMock()
        def fake_download(opts):
            Path(opts['outtmpl'].replace('%(ext)s', 'mp4')).write_bytes(b'download')
            return module.YoutubeDL.return_value
        module.YoutubeDL.side_effect = fake_download
        module.YoutubeDL.return_value.__enter__.return_value.extract_info.return_value = {'title':'Lesson'}
        rename = Path.rename
        first = self.folder / 'Lesson.mp4'
        def collision(path, dst):
            if dst == first:
                first.write_bytes(b'external')
            return rename(path, dst)
        with patch.object(media_fetch, '_yt_dlp', return_value=module), \
                patch.object(media_fetch, '_ffmpeg_dir', return_value=''), \
                patch.object(source, 'cache', self.root), patch.object(source, 'root', self.root), \
                patch.object(Path, 'rename', collision), patch.object(media_fetch.media_v1, 'register'):
            result = media_fetch.download_url('https://example.org/synthetic', 'course')
        self.assertEqual(first.read_bytes(), b'external')
        self.assertEqual((self.docs / result['path']).read_bytes(), b'download')

    def test_missing_distinguishes_access_failure(self):
        item = self.folder / 'item.txt'
        self.assertTrue(source.missing(item))
        with patch.object(Path, 'stat', side_effect=PermissionError('busy')):
            self.assertFalse(source.missing(item))

    def test_notes(self):
        item = self.folder / 'a.txt'
        item.write_text('a')
        self.note(self.folder, 'parent')
        self.note(item, 'specific')
        self.note(self.docs / 'other', 'unrelated')
        with self.assertRaises(ValueError):
            self.note(item, 'stale')
        notes = material_notes.for_read('search', {}, {'hits':[{'file':r'course\a.txt'}]})
        self.assertEqual(list(notes.values()), ['parent', 'specific'])
        documents.manage(dict(op='rename', paths=['course/a.txt'], name='b.txt'), None)
        documents.manage(dict(op='copy', paths=['course'], target='other'), None)
        self.note(self.folder / 'b.txt', '', 'specific')
        with catalog.connection() as c:
            notes = material_notes.previews(c)
        self.assertNotIn('course/a.txt', notes)
        self.assertNotIn('course/b.txt', notes)
        self.assertEqual(notes['other/course/b.txt'], 'specific')
        self.assertEqual(notes['other/course'], 'parent')

    def test_scoped_reads(self):
        long_note = '注意' * 80
        self.note(self.folder, 'course note')
        self.note(self.folder / 'a.md', long_note)
        self.note(self.folder / 'b.md', 'other file')
        with catalog.connection() as c:
            c.execute('create table unit(j text,n int,name text)')
            c.executemany('insert into unit values(?,?,?)', [('j', 1, 'course/a.md'), ('j', 2, 'course/b.md')])
            self.assertEqual(len(material_notes.previews(c)['course/a.md']), 32)
        for tool, args, result in [
            ('read_pages', {'target':'course'}, {'files':['course/a.md']}),
            ('page_image', {'job':'j', 'unit':1}, None),
            ('practice', {'job':'j'}, {'review':[{'name':'course/a.md'}]}),
            ('full_read', {'job':'j'}, {'units':[{'unit':1, 'file':'course/a.md'}]}),
            ('read_media', {}, {'files':[['course/a.md', 'x', 'y']]}),
        ]:
            with self.subTest(tool=tool):
                notes = material_notes.for_read(tool, args, result)
                self.assertEqual(list(notes.values()), ['course note', long_note])

    def test_exact_folder_prefix_on_move(self):
        src = self.folder / 'a_%'
        dst = self.folder / 'new'
        sibling = self.folder / 'a_%2'
        self.note(src, 'folder')
        self.note(src / '资料.md', 'nested')
        self.note(sibling, 'unrelated')
        with catalog.connection() as c:
            material_notes.relocate(c, [(src, dst)])
            self.assertEqual(material_notes.previews(c), {
                'course/new': 'folder', 'course/new/资料.md': 'nested', 'course/a_%2': 'unrelated'})
            material_notes.relocate(c, [(dst, None)])
            self.assertEqual(material_notes.previews(c), {'course/a_%2': 'unrelated'})

    def test_batched_note_lookup(self):
        self.note(self.folder, 'parent')
        self.note(self.folder / '999.md', 'last')
        with catalog.connection() as c:
            names = [f'course/{n}.md' for n in range(1000)]
            notes = material_notes.lookup(c, names + names)
            self.assertEqual(list(notes.values()), ['parent', 'last'])

    def test_import_preserves_named_stream(self):
        src = self.root / 'stream.md'
        src.write_bytes(b'body')
        try:
            Path(str(src) + ':notes').write_bytes(b'keep')
        except OSError:
            self.skipTest('volume has no named streams')
        result = file_import.import_paths([src], 'course', True)
        self.assertEqual(result, {'count': 1, 'errors': []})
        self.assertEqual(Path(str(self.folder / src.name) + ':notes').read_bytes(), b'keep')
        self.assertFalse(src.exists())

    def test_move_and_paste(self):
        src = self.root / 'files'
        src.mkdir()
        item = src / 'a.txt'
        item.write_text('ok')
        (src / 'unsupported.xyz').write_text('keep')
        result = file_import.import_paths([item], 'course', False)
        self.assertEqual(result, {'count':1, 'errors':[]})
        self.assertTrue(item.exists())
        self.assertTrue(file_import.import_paths([item], 'course', True)['errors'])
        self.assertTrue(item.exists())
        result = file_import.import_paths([src], 'course', True)
        self.assertEqual(result['count'], 1)
        self.assertEqual(len(result['errors']), 1)
        self.assertFalse(item.exists())
        self.assertTrue((src / 'unsupported.xyz').exists())
        self.assertEqual((self.folder / 'files/a.txt').read_text(), 'ok')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows clipboard')
    def test_clipboard_effect(self):
        import win32con
        from unittest.mock import Mock
        fake = Mock()
        fake.RegisterClipboardFormat.return_value = 50000
        item = self.root / 'note.md'
        with patch.dict('sys.modules', win32clipboard=fake):
            for effect, move in [(2, True), (1, False), (5, False), (3, False), (None, False), (b'?', False)]:
                data = {win32con.CF_HDROP: (str(item),)}
                if effect is not None:
                    data[50000] = effect.to_bytes(4, 'little') if isinstance(effect, int) else effect
                fake.IsClipboardFormatAvailable.side_effect = data.__contains__
                fake.GetClipboardData.side_effect = data.__getitem__
                self.assertEqual(file_import.clipboard(), ([item], move))
                fake.RegisterClipboardFormat.assert_called_with('Preferred DropEffect')
            self.assertEqual(fake.CloseClipboard.call_count, 6)

    def test_paste_between_folders(self):
        src = self.folder / 'lesson.md'
        src.write_text('read')
        self.note(src, 'hint')
        for move, target in [(False, 'other'), (True, 'next')]:
            (self.docs / target).mkdir(exist_ok=True)
            result = file_import.import_paths([src], target, move, paste=True)
            self.assertEqual(result, {'count': 1, 'errors': []})
            self.assertEqual(src.exists(), not move)
            with catalog.connection() as c:
                notes = material_notes.previews(c)
            self.assertEqual(notes[target + '/lesson.md'], 'hint')
            self.assertEqual('course/lesson.md' in notes, not move)

    def test_first_inbox_import(self):
        src = self.root / 'first.md'
        src.write_text('ok')
        result = file_import.import_paths([src], catalog.INBOX, True)
        self.assertEqual(result['count'], 1)
        self.assertEqual((self.docs / catalog.INBOX / src.name).read_text(), 'ok')
        self.assertFalse(src.exists())

    def test_failure_preserves_source(self):
        src = self.root / 'a.txt'
        src.write_text('keep')
        with patch.object(source, 'digest', side_effect=['a','b']):
            self.assertTrue(file_import.import_paths([src], 'course', True)['errors'])
        self.assertEqual(src.read_text(), 'keep')
        self.assertFalse(list(self.folder.iterdir()))
        with patch.object(catalog, 'record', side_effect=OSError('failure')):
            self.assertTrue(file_import.import_paths([src], 'course', True)['errors'])
        self.assertEqual(src.read_text(), 'keep')
