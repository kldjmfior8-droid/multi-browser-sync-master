import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.backup_manager import BackupManager
from core.bookmark_engine import BookmarkEngine, BookmarkNode, BookmarkTree
from core.browser_detector import BrowserDetector, BrowserInfo


def make_tree(*urls):
    tree = BookmarkTree()
    folder = BookmarkNode('测试目录 🚀')
    for url in urls:
        folder.add_child(BookmarkNode('测试书签', 'url', url))
    tree.toolbar.add_child(folder)
    return tree


class BookmarkSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name) / 'User Data' / 'Default'
        self.profile.mkdir(parents=True)
        self.local = self.profile / 'Bookmarks'
        self.account = self.profile / 'AccountBookmarks'
        self.browser = BrowserInfo('chrome', 'Google Chrome', 'chrome.exe')
        self.browser.installed = True
        self.browser.profiles = [{'id': 'Default', 'name': '测试账号',
                                  'bookmarks_path': str(self.local), 'path': str(self.profile)}]
        self.source = make_tree('https://source.example/', 'https://shared.example/')

    def seed_dual_store(self):
        self.assertTrue(BookmarkEngine.write_chromium(make_tree('https://local-old.example/'), str(self.local)))
        self.assertTrue(BookmarkEngine.write_chromium(make_tree('https://account-old.example/',
                                                              'https://shared.example/'), str(self.account)))

    def sync(self, mode='overwrite'):
        return BookmarkEngine.write_tree_to_browser(self.source, self.browser, 'Default', mode)

    def test_overwrite_removes_old_urls_in_both_stores(self):
        self.seed_dual_store()
        self.assertTrue(self.sync())
        self.assertEqual(BookmarkEngine.read_chromium(str(self.local)).total_urls(), 2)
        self.assertEqual(BookmarkEngine.read_chromium(str(self.account)).total_urls(), 0)
        actual = BookmarkEngine.read_tree_from_browser(self.browser, 'Default')
        self.assertEqual(BookmarkEngine.tree_signature(actual), BookmarkEngine.tree_signature(self.source))
        self.assertEqual(actual.total_urls(), 2)

    def test_overwrite_removes_old_empty_folders_and_preserves_duplicates(self):
        self.seed_dual_store()
        self.source.toolbar.children[0].add_child(BookmarkNode('第二条同网址', 'url', 'https://source.example/'))
        self.source.other.add_child(BookmarkNode('空目录'))
        self.assertTrue(self.sync())
        actual = BookmarkEngine.read_tree_from_browser(self.browser, 'Default')
        self.assertEqual(BookmarkEngine.tree_signature(actual), BookmarkEngine.tree_signature(self.source))

    def test_merge_preserves_account_store_and_deduplicates_across_stores(self):
        self.seed_dual_store()
        account_bytes = self.account.read_bytes()
        self.source.toolbar.children[0].add_child(BookmarkNode('已在本地', 'url', 'https://local-old.example/'))
        self.assertTrue(self.sync('merge'))
        self.assertEqual(self.account.read_bytes(), account_bytes)
        actual = BookmarkEngine.read_tree_from_browser(self.browser, 'Default')
        self.assertEqual(actual.total_urls(), 4)
        self.assertEqual({url for _, url in actual.get_all_urls()},
                         {'https://local-old.example/', 'https://account-old.example/',
                          'https://shared.example/', 'https://source.example/'})

    def test_local_only_profile_does_not_create_account_store(self):
        self.assertTrue(self.sync())
        self.assertFalse(self.account.exists())
        self.assertEqual(BookmarkEngine.tree_signature(BookmarkEngine.read_chromium(str(self.local))),
                         BookmarkEngine.tree_signature(self.source))

    def test_account_only_profile_is_scanned_and_overwritten(self):
        BookmarkEngine.write_chromium(make_tree('https://old.example/'), str(self.account))
        profiles = BrowserDetector().scan_chromium_profiles(str(self.profile.parent))
        self.assertEqual(profiles[0]['bookmark_count'], 1)
        self.assertTrue(self.sync())
        self.assertEqual(BookmarkEngine.read_tree_from_browser(self.browser).total_urls(), 2)

    def test_scanner_counts_both_stores(self):
        self.seed_dual_store()
        profiles = BrowserDetector().scan_chromium_profiles(str(self.profile.parent))
        self.assertEqual(profiles[0]['bookmark_count'], 3)

    def test_second_store_write_failure_rolls_back_both_files(self):
        self.seed_dual_store()
        before = {path: path.read_bytes() for path in (self.local, self.account)}
        real_write = BookmarkEngine.write_chromium
        def fail_account(tree, path, **kwargs):
            return False if path == str(self.account) else real_write(tree, path, **kwargs)
        with patch.object(BookmarkEngine, 'write_chromium', side_effect=fail_account):
            with self.assertRaises(OSError):
                self.sync()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_readback_mismatch_rolls_back(self):
        self.seed_dual_store()
        before = {path: path.read_bytes() for path in (self.local, self.account)}
        with patch.object(BookmarkEngine, 'write_chromium', return_value=True):
            with self.assertRaises(OSError):
                self.sync()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_corrupt_account_file_blocks_write(self):
        self.seed_dual_store()
        self.account.write_text('{invalid', encoding='utf-8')
        before = self.local.read_bytes()
        with self.assertRaises(json.JSONDecodeError):
            self.sync()
        self.assertEqual(self.local.read_bytes(), before)
        self.assertEqual(self.account.read_text(), '{invalid')

    def test_missing_explicit_profile_never_falls_back(self):
        self.seed_dual_store()
        before = self.local.read_bytes()
        with self.assertRaises(ValueError):
            BookmarkEngine.write_tree_to_browser(self.source, self.browser, 'removed-profile')
        self.assertEqual(self.local.read_bytes(), before)

    def test_incomplete_roots_are_rejected(self):
        self.seed_dual_store()
        self.account.write_text('{"roots": {}}', encoding='utf-8')
        before = self.local.read_bytes()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(self.local.read_bytes(), before)

    def empty_account_store(self):
        self.account.write_text(json.dumps({
            'version': 1, 'roots': {}, 'checksum': hashlib.md5(b'').hexdigest(),
        }), encoding='utf-8')

    def preferences(self, sync):
        (self.profile / 'Preferences').write_text(json.dumps({'sync': sync}), encoding='utf-8')

    def test_chrome_disabled_account_store_is_valid_and_kept_inactive(self):
        self.empty_account_store()
        self.preferences({'bookmarks': False, 'keep_everything_synced': False})
        inactive_bytes = self.account.read_bytes()
        self.assertEqual(BookmarkEngine.read_chromium(str(self.account), strict=True).total_urls(), 0)
        self.assertTrue(self.sync())
        self.assertEqual(self.account.read_bytes(), inactive_bytes)
        self.assertEqual(BookmarkEngine.tree_signature(BookmarkEngine.read_chromium(str(self.local), strict=True)),
                         BookmarkEngine.tree_signature(self.source))

    def test_empty_account_store_accepts_merge_without_activating_it(self):
        self.empty_account_store()
        inactive_bytes = self.account.read_bytes()
        self.assertTrue(self.sync('merge'))
        self.assertEqual(self.account.read_bytes(), inactive_bytes)
        self.assertEqual(BookmarkEngine.read_tree_from_browser(self.browser).total_urls(), 2)

    def test_empty_local_roots_remain_invalid(self):
        self.empty_account_store()
        self.local.write_bytes(self.account.read_bytes())
        with self.assertRaises(ValueError):
            self.sync()

    def test_partial_account_roots_remain_invalid(self):
        self.seed_dual_store()
        data = json.loads(self.account.read_text(encoding='utf-8'))
        del data['roots']['bookmark_bar']
        self.account.write_text(json.dumps(data), encoding='utf-8')
        before = self.local.read_bytes()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(self.local.read_bytes(), before)

    def test_enabled_bookmark_cloud_sync_blocks_overwrite_before_changes(self):
        self.seed_dual_store()
        before = {path: path.read_bytes() for path in (self.local, self.account)}
        for sync in ({'bookmarks': True, 'keep_everything_synced': False},
                     {'keep_everything_synced': True}):
            self.preferences(sync)
            with self.assertRaisesRegex(ValueError, '云同步仍开启'):
                self.sync()
            for path, content in before.items():
                self.assertEqual(path.read_bytes(), content)

    def test_disabled_cloud_sync_writes_source_locally_and_clears_old_account(self):
        self.seed_dual_store()
        self.preferences({'bookmarks': False, 'keep_everything_synced': False})
        self.assertTrue(self.sync())
        self.assertEqual(BookmarkEngine.read_chromium(str(self.account)).total_urls(), 0)
        self.assertEqual(BookmarkEngine.tree_signature(BookmarkEngine.read_chromium(str(self.local))),
                         BookmarkEngine.tree_signature(self.source))

    def test_merge_with_cloud_sync_keeps_account_bytes_and_avoids_duplicate_ids(self):
        self.seed_dual_store()
        self.preferences({'bookmarks': True})
        before = self.account.read_bytes()
        self.assertTrue(self.sync('merge'))
        self.assertEqual(self.account.read_bytes(), before)
        def ids(node):
            return {node['id']}.union(*(ids(child) for child in node.get('children', [])))
        local = json.loads(self.local.read_text(encoding='utf-8'))
        account = json.loads(self.account.read_text(encoding='utf-8'))
        local_ids = set().union(*(ids(root) for root in local['roots'].values()))
        account_ids = set().union(*(ids(root) for root in account['roots'].values()))
        self.assertFalse(local_ids & account_ids)

    def test_backup_and_restore_include_both_stores(self):
        self.seed_dual_store()
        before = {path: path.read_bytes() for path in (self.local, self.account)}
        manager = BackupManager(str(Path(self.temp.name) / 'backups'))
        snapshot = manager.create_snapshot({'chrome': self.browser}, 'overwrite', 'source', ['target'])
        self.assertTrue(self.sync())
        self.assertTrue(manager.restore_snapshot(snapshot)[0])
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_restore_preserves_missing_local_file(self):
        BookmarkEngine.write_chromium(make_tree('https://old.example/'), str(self.account))
        before = self.account.read_bytes()
        manager = BackupManager(str(Path(self.temp.name) / 'backups'))
        snapshot = manager.create_snapshot({'chrome': self.browser}, 'overwrite', 'source', ['target'])
        self.assertTrue(self.sync())
        self.assertTrue(self.local.exists())
        self.assertTrue(manager.restore_snapshot(snapshot)[0])
        self.assertFalse(self.local.exists())
        self.assertEqual(self.account.read_bytes(), before)

    def test_firefox_menu_survives_chromium_conversion(self):
        self.source.menu.add_child(BookmarkNode('菜单链接', 'url', 'https://menu.example/'))
        self.assertTrue(self.sync())
        actual = BookmarkEngine.read_tree_from_browser(self.browser)
        self.assertEqual(actual.total_urls(), 3)
        self.assertEqual(actual.other.children[0].title, '书签菜单')

    def test_writer_uses_chromium_checksums_epoch_and_unique_ids(self):
        self.seed_dual_store()
        self.assertTrue(self.sync())
        all_ids = []
        for path in (self.local, self.account):
            data = json.loads(path.read_text(encoding='utf-8'))
            md5, sha256 = hashlib.md5(), hashlib.sha256()
            def visit(node):
                all_ids.append(node['id'])
                encoded = node['id'].encode() + node['name'].encode('utf-16-le') + node['type'].encode()
                if node['type'] == 'url':
                    encoded += node['url'].encode()
                md5.update(encoded)
                sha256.update(encoded)
                self.assertGreater(int(node['date_added']), 11644473600000000)
                for child in node.get('children', []):
                    visit(child)
            for root in ('bookmark_bar', 'other', 'synced'):
                visit(data['roots'][root])
            self.assertEqual(data['checksum'], md5.hexdigest())
            self.assertEqual(data['checksum_sha256'], sha256.hexdigest())
        self.assertEqual(len(all_ids), len(set(all_ids)))


if __name__ == '__main__':
    unittest.main()
