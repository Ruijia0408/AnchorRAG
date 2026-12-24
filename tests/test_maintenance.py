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
