import os
import json
import time
import hashlib
import sqlite3
import shutil
import tempfile
import secrets
import string
import uuid
from urllib.parse import urlparse
from typing import Dict, List, Optional, Tuple, Any

# Mozilla Golden Ratio Constant for URL Hashing
GOLDEN_RATIO = 0x9E3779B9
CHROMIUM_EPOCH_OFFSET_US = 11644473600000000

def rotate_left5(val: int) -> int:
    return ((val << 5) | (val >> 27)) & 0xffffffff

def add_to_hash(h: int, v: int) -> int:
    return (GOLDEN_RATIO * (rotate_left5(h) ^ v)) & 0xffffffff

def hash_simple(b_url: bytes, length: int) -> int:
    h = 0
    for i in range(length):
        h = add_to_hash(h, b_url[i])
    return h

def mozilla_url_hash(url: str) -> int:
    b_url = url.encode('utf-8')
    length = len(b_url)
    prefix_idx = b_url.find(b':')
    if prefix_idx == -1:
        prefix_hash = 0
    else:
        prefix_hash = hash_simple(b_url, prefix_idx)
    total_hash = hash_simple(b_url, length)
    return ((prefix_hash & 0xffff) << 32) + total_hash

def get_rev_host(url: str) -> str:
    try:
        host = urlparse(url).hostname or ''
        return host[::-1] + '.' if host else '.'
    except Exception:
        return '.'

CHARS_GUID = string.ascii_letters + string.digits + '-_'
def gen_firefox_guid() -> str:
    return ''.join(secrets.choice(CHARS_GUID) for _ in range(12))


class BookmarkNode:
    def __init__(self, title: str, node_type: str = 'folder', url: str = '', date_added: int = 0):
        self.title = title
        self.type = node_type  # 'folder' or 'url' or 'separator'
        self.url = url
        self.children: List['BookmarkNode'] = []
        self.date_added = date_added or int(time.time() * 1000000)

    def add_child(self, child: 'BookmarkNode'):
        self.children.append(child)

    def count_urls(self) -> int:
        if self.type == 'url':
            return 1
        return sum(child.count_urls() for child in self.children)

    def count_folders(self) -> int:
        if self.type == 'url':
            return 0
        return 1 + sum(child.count_folders() for child in self.children)

    def flatten_urls(self) -> List[Tuple[str, str]]:
        """Returns list of (title, url)"""
        items = []
        if self.type == 'url':
            items.append((self.title, self.url))
        for ch in self.children:
            items.extend(ch.flatten_urls())
        return items

    def clone(self) -> 'BookmarkNode':
        new_node = BookmarkNode(self.title, self.type, self.url, self.date_added)
        for ch in self.children:
            new_node.children.append(ch.clone())
        return new_node

    def to_dict(self) -> Dict[str, Any]:
        return {
            'title': self.title,
            'type': self.type,
            'url': self.url,
            'date_added': self.date_added,
            'children': [c.to_dict() for c in self.children]
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'BookmarkNode':
        node = cls(
            title=data.get('title', ''),
            node_type=data.get('type', 'folder'),
            url=data.get('url', ''),
            date_added=data.get('date_added', 0)
        )
        for ch_data in data.get('children', []):
            node.children.append(cls.from_dict(ch_data))
        return node


class BookmarkTree:
    def __init__(self):
        self.toolbar = BookmarkNode('书签栏', 'folder')
        self.other = BookmarkNode('其他书签', 'folder')
        self.synced = BookmarkNode('移动设备书签', 'folder')
        self.menu = BookmarkNode('书签菜单', 'folder')  # Used by Firefox

    def total_urls(self) -> int:
        return (self.toolbar.count_urls() +
                self.other.count_urls() +
                self.synced.count_urls() +
                self.menu.count_urls())

    def total_folders(self) -> int:
        return (self.toolbar.count_folders() +
                self.other.count_folders() +
                self.synced.count_folders() +
                self.menu.count_folders())

    def get_all_urls(self) -> List[Tuple[str, str]]:
        all_items = []
        all_items.extend(self.toolbar.flatten_urls())
        all_items.extend(self.other.flatten_urls())
        all_items.extend(self.synced.flatten_urls())
        all_items.extend(self.menu.flatten_urls())
        return all_items

    def clone(self) -> 'BookmarkTree':
        t = BookmarkTree()
        t.toolbar = self.toolbar.clone()
        t.other = self.other.clone()
        t.synced = self.synced.clone()
        t.menu = self.menu.clone()
        return t

    def merge_from(self, source_tree: 'BookmarkTree', existing_urls=None):
        """Merge bookmarks from source_tree, avoiding duplicating existing URLs in the same section"""
        existing_urls = set(existing_urls or ()) | {u for _, u in self.get_all_urls()}
        
        def merge_nodes(target_parent: BookmarkNode, src_parent: BookmarkNode):
            for src_child in src_parent.children:
                if src_child.type == 'url':
                    if src_child.url not in existing_urls:
                        target_parent.add_child(src_child.clone())
                        existing_urls.add(src_child.url)
                elif src_child.type == 'folder':
                    # Find matching folder by name in target
                    matching_target_folder = None
                    for tc in target_parent.children:
                        if tc.type == 'folder' and tc.title == src_child.title:
                            matching_target_folder = tc
                            break
                    if not matching_target_folder:
                        matching_target_folder = BookmarkNode(src_child.title, 'folder')
                        target_parent.add_child(matching_target_folder)
                    merge_nodes(matching_target_folder, src_child)

        merge_nodes(self.toolbar, source_tree.toolbar)
        merge_nodes(self.other, source_tree.other)
        merge_nodes(self.synced, source_tree.synced)
        merge_nodes(self.menu, source_tree.menu)


class BookmarkEngine:
    @staticmethod
    def chromium_bookmark_paths(bookmarks_path: str) -> List[str]:
        """Both stores contribute to the bookmarks displayed by Chromium."""
        return [bookmarks_path, os.path.join(os.path.dirname(bookmarks_path), 'AccountBookmarks')]

    @staticmethod
    def read_chromium_profile(bookmarks_path: str, strict: bool = False) -> BookmarkTree:
        tree = BookmarkTree()
        for path in BookmarkEngine.chromium_bookmark_paths(bookmarks_path):
            if not os.path.exists(path):
                continue
            stored = BookmarkEngine.read_chromium(path, strict=strict)
            for section in ('toolbar', 'other', 'synced'):
                # Preserve duplicate entries and folders from the two stores.
                getattr(tree, section).children.extend(getattr(stored, section).children)
        return tree

    @staticmethod
    def read_chromium(file_path: str, strict: bool = False) -> BookmarkTree:
        tree = BookmarkTree()
        if not os.path.exists(file_path):
            return tree

        try:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                data = json.load(f)
        except Exception:
            if strict:
                raise
            return tree

        if strict and (not isinstance(data, dict) or not isinstance(data.get('roots'), dict)):
            raise ValueError(f'书签文件结构无效: {file_path}')
        # Chrome removes the account roots when account bookmark sync is off.
        # This is a valid inactive store, not a corrupt local Bookmarks file.
        empty_account = (
            os.path.basename(file_path) == 'AccountBookmarks'
            and isinstance(data, dict) and data.get('version') == 1
            and data.get('roots') == {}
            and data.get('checksum') == hashlib.md5(b'').hexdigest()
            and data.get('checksum_sha256', hashlib.sha256(b'').hexdigest())
                == hashlib.sha256(b'').hexdigest()
        )
        if empty_account:
            return tree
        if strict:
            for root in ('bookmark_bar', 'other', 'synced'):
                node = data['roots'].get(root)
                if not isinstance(node, dict) or not isinstance(node.get('children'), list):
                    raise ValueError(f'书签根目录无效: {file_path} ({root})')

        def parse_node(node_dict: Dict[str, Any]) -> BookmarkNode:
            ntype = node_dict.get('type', 'folder')
            title = node_dict.get('name', '')
            url = node_dict.get('url', '') if ntype == 'url' else ''
            date_added = int(node_dict.get('date_added', 0) or 0)
            if date_added >= CHROMIUM_EPOCH_OFFSET_US:
                date_added -= CHROMIUM_EPOCH_OFFSET_US
            
            bnode = BookmarkNode(title, ntype, url, date_added)
            if ntype == 'folder':
                for child in node_dict.get('children', []):
                    bnode.add_child(parse_node(child))
            return bnode

        roots = data.get('roots', {})
        if 'bookmark_bar' in roots:
            bar_node = roots['bookmark_bar']
            tree.toolbar.title = bar_node.get('name', '书签栏')
            for ch in bar_node.get('children', []):
                tree.toolbar.add_child(parse_node(ch))

        if 'other' in roots:
            other_node = roots['other']
            tree.other.title = other_node.get('name', '其他书签')
            for ch in other_node.get('children', []):
                tree.other.add_child(parse_node(ch))

        if 'synced' in roots:
            synced_node = roots['synced']
            tree.synced.title = synced_node.get('name', '移动设备书签')
            for ch in synced_node.get('children', []):
                tree.synced.add_child(parse_node(ch))

        return tree

    @staticmethod
    def write_chromium(tree: BookmarkTree, target_file_path: str, start_id: int = 1, strict: bool = False) -> bool:
        node_id_counter = start_id

        # Chromium has no menu root. Keep Firefox's menu as a named folder.
        tree = tree.clone()
        if tree.menu.children:
            tree.other.add_child(tree.menu.clone())

        def convert_node(bnode: BookmarkNode, root_name: Optional[str] = None) -> Dict[str, Any]:
            nonlocal node_id_counter
            current_id = str(node_id_counter)
            node_id_counter += 1

            if bnode.type == 'folder':
                children = [convert_node(ch) for ch in bnode.children]
                return {
                    'children': children,
                    'date_added': str(bnode.date_added + CHROMIUM_EPOCH_OFFSET_US),
                    'date_modified': str(int(time.time() * 1000000) + CHROMIUM_EPOCH_OFFSET_US),
                    'id': current_id,
                    'guid': str(uuid.uuid4()),
                    'name': root_name if root_name else bnode.title,
                    'type': 'folder'
                }
            else:
                return {
                    'date_added': str(bnode.date_added + CHROMIUM_EPOCH_OFFSET_US),
                    'id': current_id,
                    'guid': str(uuid.uuid4()),
                    'name': bnode.title,
                    'type': 'url',
                    'url': bnode.url
                }

        roots = {
            'bookmark_bar': convert_node(tree.toolbar, '书签栏'),
            'other': convert_node(tree.other, '其他书签'),
            'synced': convert_node(tree.synced, '移动设备书签')
        }

        # Calculate Chromium Checksum (MD5 of nodes)
        md5 = hashlib.md5()
        sha256 = hashlib.sha256()
        def update_checksum(node):
            encoded = (node['id'].encode('utf-8') +
                       node['name'].encode('utf-16-le') +
                       node['type'].encode('utf-8'))
            if node['type'] == 'url':
                encoded += node.get('url', '').encode('utf-8')
            md5.update(encoded)
            sha256.update(encoded)
            for ch in node.get('children', []):
                update_checksum(ch)

        for rk in ['bookmark_bar', 'other', 'synced']:
            update_checksum(roots[rk])

        result_data = {
            'checksum': md5.hexdigest(),
            'checksum_sha256': sha256.hexdigest(),
            'roots': roots,
            'version': 1
        }

        os.makedirs(os.path.dirname(target_file_path), exist_ok=True)
        # Atomic write via temp file
        temp_file = target_file_path + f'.tmp_{os.getpid()}'
        try:
            with open(temp_file, 'w', encoding='utf-8') as f:
                json.dump(result_data, f, ensure_ascii=False, indent=2)
            if os.path.exists(target_file_path):
                os.replace(temp_file, target_file_path)
            else:
                os.rename(temp_file, target_file_path)
            return True
        except Exception as error:
            if os.path.exists(temp_file):
                try: os.remove(temp_file)
                except Exception: pass
            if strict:
                raise OSError(f'写入书签文件失败: {target_file_path}\n{type(error).__name__}: {error}') from error
            return False

    @staticmethod
    def read_firefox(places_sqlite_path: str, strict: bool = False) -> BookmarkTree:
        tree = BookmarkTree()
        if not os.path.exists(places_sqlite_path):
            return tree

        conn = None
        tmp_dir = None
        try:
            # Try direct read-only URI (reads places.sqlite + places.sqlite-wal in real-time)
            try:
                conn = sqlite3.connect(f"file:{places_sqlite_path}?mode=ro", uri=True, timeout=3.0)
            except Exception:
                tmp_dir = tempfile.mkdtemp()
                tmp_db = os.path.join(tmp_dir, 'places.sqlite')
                shutil.copy2(places_sqlite_path, tmp_db)
                wal = places_sqlite_path + '-wal'
                shm = places_sqlite_path + '-shm'
                if os.path.exists(wal): shutil.copy2(wal, os.path.join(tmp_dir, 'places.sqlite-wal'))
                if os.path.exists(shm): shutil.copy2(shm, os.path.join(tmp_dir, 'places.sqlite-shm'))
                conn = sqlite3.connect(tmp_db)

            cur = conn.cursor()

            # Query all bookmarks and folders
            query = """
            SELECT b.id, b.type, b.parent, b.position, b.title, b.dateAdded, p.url
            FROM moz_bookmarks b
            LEFT JOIN moz_places p ON b.fk = p.id
            ORDER BY b.parent, b.position
            """
            cur.execute(query)
            rows = cur.fetchall()
            conn.close()
            conn = None

            nodes_by_id = {}
            children_by_parent = {}

            for bid, btype, parent, pos, title, dateAdded, url in rows:
                title = title or ''
                ntype = 'folder' if btype == 2 else ('url' if btype == 1 else 'separator')
                node = BookmarkNode(title, ntype, url or '', dateAdded or 0)
                nodes_by_id[bid] = node
                if parent not in children_by_parent:
                    children_by_parent[parent] = []
                children_by_parent[parent].append(bid)

            def build_subtree(parent_id: int, target_node: BookmarkNode):
                for child_id in children_by_parent.get(parent_id, []):
                    child_node = nodes_by_id.get(child_id)
                    if child_node and child_node.type != 'separator':
                        target_node.add_child(child_node)
                        if child_node.type == 'folder':
                            build_subtree(child_id, child_node)

            # Firefox root folder mappings:
            # 2: menu, 3: toolbar, 5: unfiled (other), 6: mobile
            build_subtree(3, tree.toolbar)
            build_subtree(5, tree.other)
            build_subtree(6, tree.synced)
            build_subtree(2, tree.menu)

            return tree
        except Exception:
            if strict:
                raise
            return tree
        finally:
            if conn is not None:
                conn.close()
            if tmp_dir and os.path.exists(tmp_dir):
                try:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                except Exception:
                    pass

    @staticmethod
    def write_firefox(tree: BookmarkTree, places_sqlite_path: str, strict: bool = False) -> bool:
        if not os.path.exists(places_sqlite_path):
            if strict:
                raise FileNotFoundError(f'找不到目标 Firefox 书签数据库: {places_sqlite_path}')
            return False

        conn = None
        try:
            conn = sqlite3.connect(places_sqlite_path, timeout=10.0)
            cur = conn.cursor()

            cur.execute('PRAGMA foreign_keys = ON;')
            conn.execute('BEGIN IMMEDIATE TRANSACTION;')

            # 1. Clear existing user bookmarks (parent > 1 or id > 6)
            cur.execute('DELETE FROM moz_bookmarks WHERE id > 6;')
            cur.execute('DELETE FROM moz_bookmarks_deleted;')
            
            # Clean places without history visits
            cur.execute('DELETE FROM moz_places WHERE id NOT IN (SELECT place_id FROM moz_historyvisits);')

            now_us = int(time.time() * 1000000)

            def insert_node(bnode: BookmarkNode, parent_id: int, pos: int):
                b_guid = gen_firefox_guid()
                if bnode.type == 'folder':
                    cur.execute(
                        '''INSERT INTO moz_bookmarks 
                           (type, fk, parent, position, title, dateAdded, lastModified, guid, syncStatus, syncChangeCounter) 
                           VALUES (2, NULL, ?, ?, ?, ?, ?, ?, 1, 1)''',
                        (parent_id, pos, bnode.title, bnode.date_added or now_us, now_us, b_guid)
                    )
                    new_folder_id = cur.lastrowid
                    for idx, ch in enumerate(bnode.children):
                        insert_node(ch, new_folder_id, idx)
                elif bnode.type == 'url':
                    url = bnode.url
                    # Check if place already exists
                    cur.execute('SELECT id, foreign_count FROM moz_places WHERE url = ?', (url,))
                    row = cur.fetchone()
                    if row:
                        place_id, fcount = row
                        cur.execute('UPDATE moz_places SET foreign_count = foreign_count + 1 WHERE id = ?', (place_id,))
                    else:
                        p_guid = gen_firefox_guid()
                        u_hash = mozilla_url_hash(url)
                        r_host = get_rev_host(url)
                        cur.execute(
                            '''INSERT INTO moz_places 
                               (url, title, rev_host, visit_count, hidden, typed, frecency, last_visit_date, guid, foreign_count, url_hash) 
                               VALUES (?, ?, ?, 0, 0, 0, 100, NULL, ?, 1, ?)''',
                            (url, bnode.title, r_host, p_guid, u_hash)
                        )
                        place_id = cur.lastrowid

                    cur.execute(
                        '''INSERT INTO moz_bookmarks 
                           (type, fk, parent, position, title, dateAdded, lastModified, guid, syncStatus, syncChangeCounter) 
                           VALUES (1, ?, ?, ?, ?, ?, ?, ?, 1, 1)''',
                        (place_id, parent_id, pos, bnode.title, bnode.date_added or now_us, now_us, b_guid)
                    )

            # Insert children into Firefox root folders
            # 3: toolbar
            for idx, ch in enumerate(tree.toolbar.children):
                insert_node(ch, 3, idx)

            # 5: unfiled (other)
            for idx, ch in enumerate(tree.other.children):
                insert_node(ch, 5, idx)

            # 6: mobile
            for idx, ch in enumerate(tree.synced.children):
                insert_node(ch, 6, idx)

            # 2: menu
            for idx, ch in enumerate(tree.menu.children):
                insert_node(ch, 2, idx)

            conn.commit()
            return True
        except Exception as error:
            if conn is not None:
                conn.rollback()
            if strict:
                raise OSError(f'写入 Firefox 书签失败: {places_sqlite_path}\n{type(error).__name__}: {error}') from error
            return False
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def read_tree_from_browser(browser_info, profile_id: Optional[str] = None, strict: bool = False) -> BookmarkTree:
        if not browser_info:
            return BookmarkTree()

        # Find target profile
        target_profile = None
        if profile_id:
            for p in browser_info.profiles:
                if p.get('id') == profile_id:
                    target_profile = p
                    break
        if profile_id and not target_profile:
            raise ValueError(f'找不到指定的浏览器配置: {profile_id}')
        if not target_profile:
            target_profile = browser_info.active_profile

        if not target_profile:
            return BookmarkTree()

        bm_path = target_profile.get('bookmarks_path', '')
        paths = [bm_path] if browser_info.key == 'firefox' else BookmarkEngine.chromium_bookmark_paths(bm_path)
        if strict and not any(os.path.isfile(path) for path in paths):
            raise ValueError('找不到基准源书签文件，请重新扫描后重试')
        if browser_info.key == 'firefox':
            return BookmarkEngine.read_firefox(bm_path, strict=strict)
        else:
            return BookmarkEngine.read_chromium_profile(bm_path, strict=strict)

    @staticmethod
    def write_tree_to_browser(tree: BookmarkTree, browser_info, profile_id: Optional[str] = None, mode: str = 'overwrite') -> bool:
        if not browser_info:
            return False
        if mode not in ('overwrite', 'merge'):
            raise ValueError(f'未知的同步模式: {mode}')

        # Find target profile
        target_profile = None
        if profile_id:
            for p in browser_info.profiles:
                if p.get('id') == profile_id:
                    target_profile = p
                    break
        if profile_id and not target_profile:
            raise ValueError(f'找不到指定的目标配置: {profile_id}')
        if not target_profile:
            target_profile = browser_info.active_profile

        if not target_profile:
            return False

        bm_path = target_profile.get('bookmarks_path', '')
        if not bm_path:
            return False

        if browser_info.key != 'firefox':
            return BookmarkEngine.write_chromium_profile(tree, bm_path, mode=mode)

        final_tree = tree
        if mode == 'merge':
            existing_tree = BookmarkEngine.read_tree_from_browser(browser_info, profile_id=target_profile.get('id'))
            existing_tree.merge_from(tree)
            final_tree = existing_tree

        if browser_info.key == 'firefox':
            return BookmarkEngine.write_firefox(final_tree, bm_path, strict=True)
        else:
            return BookmarkEngine.write_chromium(final_tree, bm_path)

    @staticmethod
    def write_chromium_profile(tree: BookmarkTree, bookmarks_path: str, mode: str = 'overwrite') -> bool:
        """Replace both stores, or merge new entries without moving existing ones.

        Source bookmarks always go to the local store. Account data can be
        discarded by Chrome when cloud sync is disabled or metadata is reset.
        All original bytes are held for rollback even when snapshots are off.
        """
        if mode not in ('overwrite', 'merge'):
            raise ValueError(f'未知的同步模式: {mode}')
        local_path, account_path = BookmarkEngine.chromium_bookmark_paths(bookmarks_path)
        paths = [local_path, account_path] if os.path.exists(account_path) else [local_path]
        if mode == 'overwrite':
            BookmarkEngine.require_chromium_bookmark_sync_off(bookmarks_path)
        originals = {}
        modified_paths = []
        try:
            for path in paths:
                if os.path.exists(path):
                    with open(path, 'rb') as f:
                        originals[path] = f.read()
                else:
                    originals[path] = None
            existing = BookmarkEngine.read_chromium_profile(bookmarks_path, strict=True)
            if mode == 'merge':
                final_tree = BookmarkEngine.read_chromium(local_path, strict=True)
                final_tree.merge_from(tree, existing_urls={u for _, u in existing.get_all_urls()})
                writes = {local_path: final_tree}
            else:
                writes = {local_path: tree}
                if account_path in paths:
                    account_tree = BookmarkEngine.read_chromium(account_path, strict=True)
                    if any(getattr(account_tree, section).children for section in ('toolbar', 'other', 'synced')):
                        writes[account_path] = BookmarkTree()

            for path, expected in writes.items():
                start_id = 1
                # IDs are shared by the local and account model in Chromium.
                other_path = account_path if path == local_path else local_path
                def max_id(node):
                    return max([int(node.get('id', 0))] + [max_id(ch) for ch in node.get('children', [])])
                if os.path.exists(other_path):
                    with open(other_path, encoding='utf-8') as f:
                        other_data = json.load(f)
                    start_id = max((max_id(root) for root in other_data['roots'].values()), default=0) + 1
                modified_paths.append(path)
                if not BookmarkEngine.write_chromium(expected, path, start_id=start_id, strict=True):
                    raise OSError(f'无法写入书签文件: {path}')
                # Compare the full tree: order, titles, folder paths and duplicates.
                actual = BookmarkEngine.read_chromium(path, strict=True)
                expected = expected.clone()
                if expected.menu.children:
                    expected.other.add_child(expected.menu.clone())
                    expected.menu.children = []
                if BookmarkEngine.tree_signature(actual) != BookmarkEngine.tree_signature(expected):
                    raise OSError(f'写入后书签核对失败: {path}')
            if mode == 'overwrite':
                expected_profile = tree.clone()
                if expected_profile.menu.children:
                    expected_profile.other.add_child(expected_profile.menu.clone())
                    expected_profile.menu.children = []
                actual_profile = BookmarkEngine.read_chromium_profile(bookmarks_path, strict=True)
                if BookmarkEngine.tree_signature(actual_profile) != BookmarkEngine.tree_signature(expected_profile):
                    raise OSError(f'写入后账号整体书签核对失败: {bookmarks_path}')
            return True
        except Exception as error:
            rollback_errors = []
            for path in modified_paths:
                original = originals[path]
                try:
                    if original is None:
                        if os.path.exists(path):
                            os.remove(path)
                    else:
                        temp_path = path + f'.rollback_{os.getpid()}'
                        with open(temp_path, 'wb') as f:
                            f.write(original)
                        os.replace(temp_path, path)
                except Exception as rollback_error:
                    rollback_errors.append(f'{path}: {rollback_error}')
            if rollback_errors:
                raise OSError(f'同步失败: {error}\n部分文件还原失败:\n' + '\n'.join(rollback_errors)) from error
            raise

    @staticmethod
    def require_chromium_bookmark_sync_off(bookmarks_path: str):
        preferences_path = os.path.join(os.path.dirname(bookmarks_path), 'Preferences')
        if not os.path.exists(preferences_path):
            return
        with open(preferences_path, encoding='utf-8') as f:
            preferences = json.load(f)
        sync = preferences.get('sync', {})
        if sync.get('bookmarks') is True or sync.get('keep_everything_synced') is True:
            raise ValueError(
                '该账号的浏览器书签云同步仍开启，无法通过本地文件可靠地全量覆盖。'
                '请先在该浏览器账号的同步设置中关闭“书签”同步，再完全退出浏览器并重试。'
                '本次未修改目标书签；同步完成后重新开启云同步，云端旧书签仍可能被合并回来。'
            )

    @staticmethod
    def tree_signature(tree: BookmarkTree):
        def node_signature(node):
            return (node.type, node.title, node.url, tuple(node_signature(ch) for ch in node.children))
        # Root labels differ between browsers and are not user-created folders.
        return tuple(tuple(node_signature(ch) for ch in getattr(tree, section).children)
                     for section in ('toolbar', 'other', 'synced', 'menu'))

    @staticmethod
    def compare_trees(source_tree: BookmarkTree, target_tree: BookmarkTree) -> Dict[str, Any]:
        src_urls = set(u for _, u in source_tree.get_all_urls())
        tgt_urls = set(u for _, u in target_tree.get_all_urls())

        to_add = src_urls - tgt_urls
        shared = src_urls & tgt_urls
        to_remove = tgt_urls - src_urls

        sample_adds = [(t, u) for t, u in source_tree.get_all_urls() if u in to_add][:10]

        return {
            'source_total': len(src_urls),
            'target_total': len(tgt_urls),
            'shared_count': len(shared),
            'to_add_count': len(to_add),
            'to_remove_count': len(to_remove),
            'sample_adds': sample_adds
        }
