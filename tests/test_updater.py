from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import updater


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.old = {'VERSION': b'1.0.5', 'control.py': b'original', 'old.py': b'old'}
        self.new = {'VERSION': b'1.0.6', 'control.py': b'new', 'added.py': b'added'}
        for name, body in self.old.items():
            (self.root / name).write_bytes(body)
        updater.atomic_write(self.root / 'Documents/example.txt', b'private')

    def apply(self):
        updater.apply(self.root, '1.0.5', '1.0.6', self.old, self.new)

    def test_corrupt_rollback_preflights_all_files(self):
        import json
        with patch.object(updater, 'probe', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.apply()
        journal = self.root / 'Background/update-pending.json'
        folder = self.root / 'Background/updates' / json.loads(journal.read_bytes())['backup']
        (folder / 'control.py').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, '校验失败'):
            updater.recover(self.root)
        self.assertTrue(journal.exists())
        for name, body in self.new.items():
            self.assertEqual((self.root / name).read_bytes(), body)
        (folder / 'control.py').write_bytes(self.old['control.py'])
        updater.recover(self.root)
        updater.recover(self.root)
        self.assertFalse(journal.exists())

    def test_recovery_preserves_external_edits(self):
        with patch.object(updater, 'probe', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.apply()
        new_file = self.root / 'added.py'
        new_file.write_bytes(b'edited')
        with self.assertRaisesRegex(ValueError, '保留现场'):
            updater.recover(self.root)
        self.assertEqual(new_file.read_bytes(), b'edited')
        self.assertEqual((self.root / 'VERSION').read_bytes(), self.new['VERSION'])

    def test_release_only_and_allowlist(self):
        for tag in ('1.0.6-rc1', 'main', '../1.0.6', '1.2'):
            with self.assertRaises(ValueError):
                updater.archive(tag)
        for name in ('Documents/a.py', 'models/model.gguf', 'Background/config.json',
                     'console/../../file.js', 'knowledge.sqlite', 'runtime/test.py'):
            self.assertFalse(updater.managed(name))

    def test_preserve_user_changes(self):
        (self.root / 'control.py').write_text('local')
        with self.assertRaisesRegex(ValueError, '本地修改'):
            self.apply()
        self.assertEqual((self.root / 'control.py').read_text(), 'local')
        self.assertFalse((self.root / 'added.py').exists())

    def test_failure_and_interruption(self):
        for failure in (RuntimeError, KeyboardInterrupt):
            with patch.object(updater, 'probe', side_effect=failure):
                with self.assertRaises(failure):
                    self.apply()
            if failure is KeyboardInterrupt:
                self.assertTrue((self.root / 'Background/update-pending.json').exists())
                updater.recover(self.root)
            self.assertFalse((self.root / 'added.py').exists())
            for name, body in self.old.items():
                self.assertEqual((self.root / name).read_bytes(), body)

    def test_install_and_receipt(self):
        with patch.object(updater, 'probe'):
            self.apply()
        self.assertEqual(updater.installed_files(self.root, '1.0.6'), self.new)
        self.assertFalse((self.root / 'old.py').exists())
        self.assertEqual((self.root / 'Documents/example.txt').read_bytes(), b'private')
        (self.root / 'control.py').write_text('changed')
        with self.assertRaisesRegex(ValueError, '本地修改'):
            updater.installed_files(self.root, '1.0.6')

    def test_recovery_does_not_overwrite_external_receipt(self):
        receipt = self.root / 'Background/updates/installed.json'
        with patch.object(updater, 'probe', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.apply()
        receipt.write_bytes(b'external')
        with self.assertRaisesRegex(ValueError, '安装记录'):
            updater.recover(self.root)
        self.assertEqual(receipt.read_bytes(), b'external')
        self.assertEqual((self.root / 'VERSION').read_bytes(), self.new['VERSION'])
        self.assertTrue((self.root / 'Background/update-pending.json').exists())

    def test_interrupted_after_receipt_restores_previous_install(self):
        receipt = self.root / 'Background/updates/installed.json'
        updater.atomic_write(receipt, b'previous')
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path.name == 'update-pending.json':
                raise KeyboardInterrupt
            return unlink(path, *args, **kwargs)

        with patch.object(updater, 'probe'), patch.object(Path, 'unlink', autospec=True, side_effect=interrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertNotEqual(receipt.read_bytes(), b'previous')
        updater.recover(self.root)
        self.assertEqual(receipt.read_bytes(), b'previous')
        self.assertEqual((self.root / 'VERSION').read_bytes(), self.old['VERSION'])

    def test_modes_and_busy_wait(self):
        try:
            import control
        except ImportError:
            self.skipTest('console dependencies missing')
        state = dict(control.update_snapshot(), mode='off', stage='idle', development=False,
                     latest='2.0.0', checked_at=0, has_update=True)
        with patch.object(control, '_upd_state', state), patch.object(control, '_check') as check, \
                patch.object(control, '_install') as install, patch.object(control, '_busy', return_value=True) as busy, \
                patch.object(control, 'sync_busy', return_value=False):
            def run():
                control.schedule_update()
                self.assertTrue(control.UPDATE_JOB.acquire(timeout=3))
                control.UPDATE_JOB.release()
            run()
            check.assert_not_called()
            state.update(mode='notify')
            run()
            check.assert_called_once()
            install.assert_not_called()
            state.update(mode='auto')
            run()
            self.assertEqual(state['stage'], 'waiting')
            install.assert_not_called()
            busy.return_value = False
            state.update(checked_at=time.time())
            run()
            install.assert_called_once_with('2.0.0', True)
