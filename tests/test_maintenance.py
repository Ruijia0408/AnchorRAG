from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import maintenance
from dbcore import write_json


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / 'knowledge.sqlite'
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('create table demo(body text)')
            conn.execute("insert into demo values ('private-text-333')")
            conn.commit()
        write_json(self.root / 'Background/settings.json', {'cpu_percent': 35})

    def test_private_full_copy_and_drill(self):
        from scripts import snapshot
        with tempfile.TemporaryDirectory() as space:
            base=Path(space).resolve()
            nested=self.root/'Documents'/'模拟课程'
            nested.mkdir(parents=True)
            (nested/'空目录').mkdir()
            (nested/'原文.txt').write_bytes(b'fixture')
            with self.assertRaises(ValueError):
                snapshot.transfer(self.root,nested/'nested',materials=True)
            snapshot.transfer(self.root,base/'copy',materials=True)
            with self.assertRaises(ValueError):
                snapshot.transfer(base/'copy',base/'partial',True)
            snapshot.transfer(base/'copy',base/'restore',True,materials=True)
            restored=base/'restore'/'Documents'/'模拟课程'
            self.assertTrue((restored/'空目录').is_dir())
            self.assertEqual((restored/'原文.txt').read_bytes(),b'fixture')
            (base/'copy'/'Documents'/'模拟课程'/'原文.txt').write_bytes(b'corrupt')
            with self.assertRaises(ValueError):
                snapshot.transfer(base/'copy',base/'bad',True,materials=True)
            self.assertFalse((base/'bad').exists())

    def test_retention_does_not_delete_or_mix_types(self):
        import os
        from scripts import snapshot
        for i in range(3):
            p=self.root/str(i)
            p.mkdir()
            (p/'snapshot.json').write_text('{}')
            os.utime(p/'snapshot.json',(100+i,100+i))
            if i==2:
                (p/'materials.json').write_text('{}')
        result=snapshot.retention(self.root,30)
        self.assertEqual([r['folder'] for r in result if r['review']],['0'])
        self.assertEqual(len(list(self.root.glob('*/snapshot.json'))),3)

    def test_incomplete_backup_is_never_published(self):
        from scripts import snapshot
        target = self.root / 'output'
        with patch.object(snapshot, 'digest', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                snapshot.transfer(self.root, target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob('.snapshot-*')))
        self.assertTrue(self.db.is_file())

    def test_restore_rejects_extra_wal_and_missing_preference(self):
        from scripts import snapshot
        source, target = self.root / 'backup', self.root / 'copy'
        snapshot.transfer(self.root, source)
        log = source / 'knowledge.sqlite-wal'
        log.write_bytes(b'untrusted')
        with self.assertRaisesRegex(ValueError, '日志'):
            snapshot.transfer(source, target, True)
        log.unlink()
        (source / 'Background/settings.json').unlink()
        with self.assertRaisesRegex(ValueError, '校验失败'):
            snapshot.transfer(source, target, True)
        self.assertFalse(target.exists())

    def test_online_backup_includes_committed_wal_only(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute('pragma journal_mode=wal')
            writer.execute("insert into demo values('committed')")
            writer.commit()
            writer.execute("insert into demo values('uncommitted')")
            folder = self.root / 'Background/backups'
            key = maintenance.snapshot(self.root)
            copy = folder / maintenance.snapshot(self.root, key)
            with closing(sqlite3.connect(copy / 'knowledge.sqlite')) as check:
                self.assertEqual(check.execute('select count(*) from demo').fetchone()[0], 2)
            writer.rollback()

    def test_restore_is_separate_and_validates_settings(self):
        key = maintenance.snapshot(self.root)
        folder = self.root / 'Background/backups'
        write_json(self.root / 'Background/settings.json', {'cpu_percent': 60})
        copy = folder / maintenance.snapshot(self.root, key)
        self.assertEqual(json.loads((copy / 'Background/settings.json').read_bytes())['cpu_percent'], 35)
        self.assertEqual(json.loads((self.root / 'Background/settings.json').read_bytes())['cpu_percent'], 60)
        (folder / key / 'Background/settings.json').write_bytes(b'{}')
        with self.assertRaisesRegex(ValueError, '校验失败'):
            maintenance.snapshot(self.root, key)
        self.assertEqual(len(list(folder.glob('restored-*'))), 1)

    def test_weekly_limit_and_storage_floor(self):
        write_json(self.root / 'Background/backup-mode.json', {'weekly': True})
        self.assertTrue(maintenance.backup_status(self.root)['due'])
        for _ in range(3):
            maintenance.snapshot(self.root, weekly=True)
        with patch('maintenance.time.time', return_value=4102444800):
            state = maintenance.backup_status(self.root)
            self.assertTrue(state['full'])
            self.assertFalse(state['due'])
        with patch('maintenance.shutil.disk_usage') as disk:
            disk.return_value.free = 0
            with self.assertRaisesRegex(ValueError, '空间不足'):
                maintenance.snapshot(self.root)

    def test_diagnostics_excludes_private_content_and_handles_bad_db(self):
        report = maintenance.diagnostics(self.root, [], {'logs': ['private-text-333'], 'checks': {'failed': 1}})
        self.assertEqual(report['review_failed'], 1)
        self.assertEqual(report['databases']['knowledge.sqlite'], '正常')
        text = (self.root / 'Reports' / maintenance.export(self.root, report)).read_text('utf8')
        self.assertNotIn('private-text-333', text)
        self.assertNotIn(self.root.name, text)
        self.db.write_bytes(b'not a database')
        self.assertEqual(maintenance.diagnostics(self.root, [], {})['databases']['knowledge.sqlite'], '无法检查')
