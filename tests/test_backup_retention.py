import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from core.backup_manager import BackupManager
from core.browser_detector import BrowserInfo


class BackupRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.backups = self.root / 'backups'
        self.profile = self.root / 'profile'
        self.profile.mkdir()
        self.local = self.profile / 'Bookmarks'
        self.account = self.profile / 'AccountBookmarks'
        self.local.write_bytes(b'local-original')
        self.account.write_bytes(b'account-original')
        browser = BrowserInfo('chrome', 'Chrome', 'chrome.exe')
        browser.installed = True
        browser.profiles = [{'id': 'Default', 'name': 'Test', 'bookmarks_path': str(self.local)}]
        self.browsers = {'chrome': browser}
        self.manager = BackupManager(str(self.backups))

    def snapshot(self):
        return self.manager.create_snapshot(self.browsers, 'test', 'source', ['target'])

    def test_only_last_successful_backup_is_kept_even_within_same_second(self):
        with patch('core.backup_manager.time.strftime', return_value='20261012_120000'):
            first = self.snapshot()
            self.local.write_bytes(b'latest-local')
            self.account.write_bytes(b'latest-account')
            second = self.snapshot()
        self.assertNotEqual(first, second)
        self.assertFalse((self.backups / first).exists())
        self.assertEqual([item['id'] for item in self.manager.list_snapshots()], [second])
        self.assertEqual((self.backups / second / 'chrome_Default_Bookmarks.json').read_bytes(), b'latest-local')
        self.assertEqual((self.backups / second / 'chrome_Default_AccountBookmarks.json').read_bytes(), b'latest-account')

    def test_failed_copy_keeps_previous_backup_and_removes_partial_snapshot(self):
        first = self.snapshot()
        before = {path.name: path.read_bytes() for path in (self.backups / first).iterdir()}
        real_copy = shutil.copy2
        def fail_second(source, destination):
            if Path(source).name == 'AccountBookmarks':
                raise PermissionError('account store unavailable')
            return real_copy(source, destination)
        with patch('core.backup_manager.shutil.copy2', side_effect=fail_second):
            with self.assertRaises(PermissionError):
                self.snapshot()
        self.assertEqual([path.name for path in self.backups.iterdir()], [first])
        self.assertEqual({path.name: path.read_bytes() for path in (self.backups / first).iterdir()}, before)

    def test_failed_manifest_write_preserves_last_successful_snapshot(self):
        first = self.snapshot()
        with patch('core.backup_manager.json.dump', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.snapshot()
        self.assertEqual([path.name for path in self.backups.iterdir()], [first])
        self.assertTrue(self.manager.restore_snapshot(first)[0])

    def test_startup_prunes_legacy_backups_but_preserves_unrelated_directories(self):
        for name in ('backup_20250101_120000', 'backup_20250102_120000'):
            directory = self.backups / name
            directory.mkdir()
            (directory / 'manifest.json').write_text(json.dumps({'id': name}), encoding='utf-8')
        unrelated = self.backups / 'notes'
        unrelated.mkdir()
        (unrelated / 'manifest.json').write_text(json.dumps({'id': 'unrelated'}), encoding='utf-8')
        manager = BackupManager(str(self.backups))
        self.assertEqual([item['id'] for item in manager.list_snapshots()], ['backup_20250102_120000'])
        self.assertFalse((self.backups / 'backup_20250101_120000').exists())
        self.assertTrue(unrelated.exists())


if __name__ == '__main__':
    unittest.main()
