import os
import shutil
import json
import time
import sys
import tempfile
from core.bookmark_engine import BookmarkEngine
from typing import Dict, List, Optional, Tuple, Any

class BackupManager:
    def __init__(self, backup_dir: Optional[str] = None):
        if not backup_dir:
            base_dir = (os.path.dirname(sys.executable) if getattr(sys, 'frozen', False)
                        else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            self.backup_dir = os.path.join(base_dir, 'backups')
        else:
            self.backup_dir = backup_dir
        os.makedirs(self.backup_dir, exist_ok=True)
        self._prune_old_backups()

    def create_snapshot(self, browsers: Dict[str, Any], action_name: str, source_desc: str, target_descs: List[str]) -> str:
        timestamp_str = time.strftime('%Y%m%d_%H%M%S')
        snapshot_id = f'backup_{timestamp_str}_{time.time_ns()}'
        snapshot_path = os.path.join(self.backup_dir, snapshot_id)
        # Build separately so a failed backup cannot overwrite the last good one.
        pending_path = tempfile.mkdtemp(prefix='.pending_', dir=self.backup_dir)

        manifest = {
            'id': snapshot_id,
            'time_str': time.strftime('%Y-%m-%d %H:%M:%S'),
            'action': action_name,
            'source': source_desc,
            'targets': target_descs,
            'files': {},
            'counts': {}
        }

        try:
            self._copy_snapshot_files(browsers, pending_path, manifest)
            manifest_path = os.path.join(pending_path, 'manifest.json')
            with open(manifest_path, 'w', encoding='utf-8') as f:
                json.dump(manifest, f, ensure_ascii=False, indent=2)
            os.rename(pending_path, snapshot_path)
        except Exception:
            # pending_path was freshly created inside this backup directory.
            shutil.rmtree(pending_path, ignore_errors=True)
            raise

        self._prune_old_backups(keep_snapshot_id=snapshot_id)
        return snapshot_id

    def _copy_snapshot_files(self, browsers, snapshot_path, manifest):

        # Backup all profiles of all installed browsers
        for key, binfo in browsers.items():
            if not binfo or not binfo.installed:
                continue

            for prof in binfo.profiles:
                prof_id = prof.get('id', 'Default')
                bm_path = prof.get('bookmarks_path', '')
                paths = ([bm_path] if key == 'firefox' else
                         BookmarkEngine.chromium_bookmark_paths(bm_path)) if bm_path else []
                existing_paths = [path for path in paths if os.path.exists(path)]
                if not existing_paths:
                    continue

                item_key = f"{key}::{prof_id}"
                manifest['counts'][item_key] = prof.get('bookmark_count', 0)

                safe_prof_id = "".join([c if c.isalnum() else "_" for c in prof_id])
                copied = []
                for path in existing_paths:
                    file_name = os.path.basename(path)
                    dest_name = f"{key}_{safe_prof_id}_{file_name}" + ('.json' if key != 'firefox' else '')
                    dest_file = os.path.join(snapshot_path, dest_name)
                    # A requested safety snapshot must include every existing store.
                    shutil.copy2(path, dest_file)
                    copied.append({'backup_name': dest_name, 'original_path': path})
                manifest['files'][item_key] = {
                    'browser_key': key,
                    'profile_id': prof_id,
                    'profile_name': prof.get('name'),
                    **copied[0],
                    'additional_files': copied[1:],
                    'absent_paths': [path for path in paths if path not in existing_paths]
                }

    def list_snapshots(self) -> List[Dict[str, Any]]:
        snapshots = []
        if not os.path.exists(self.backup_dir):
            return snapshots

        for name in os.listdir(self.backup_dir):
            if not name.startswith('backup_'):
                continue
            sp_dir = os.path.join(self.backup_dir, name)
            if not os.path.isdir(sp_dir):
                continue
            mani_path = os.path.join(sp_dir, 'manifest.json')
            if os.path.exists(mani_path):
                try:
                    with open(mani_path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    data['dir_path'] = sp_dir
                    snapshots.append(data)
                except Exception:
                    pass
        # Sort newest first
        snapshots.sort(key=lambda x: x.get('id', ''), reverse=True)
        return snapshots

    def restore_snapshot(self, snapshot_id: str, item_key: Optional[str] = None) -> Tuple[bool, str]:
        sp_dir = os.path.join(self.backup_dir, snapshot_id)
        mani_path = os.path.join(sp_dir, 'manifest.json')
        if not os.path.exists(mani_path):
            return False, f'找不到备份快照 {snapshot_id}'

        try:
            with open(mani_path, 'r', encoding='utf-8') as f:
                manifest = json.load(f)
        except Exception as e:
            return False, f'读取备份信息失败: {e}'

        files = manifest.get('files', {})
        restored = []
        errors = []

        keys_to_restore = [item_key] if item_key else list(files.keys())

        for k in keys_to_restore:
            if k not in files:
                continue
            item = files[k]
            prof_name = item.get('profile_name', k)
            store_files = [item] + item.get('additional_files', [])
            if any(not os.path.exists(os.path.join(sp_dir, entry['backup_name'])) for entry in store_files):
                errors.append(f'{k}: 备份文件丢失')
                continue

            try:
                for entry in store_files:
                    orig_path = entry['original_path']
                    os.makedirs(os.path.dirname(orig_path), exist_ok=True)
                    shutil.copy2(os.path.join(sp_dir, entry['backup_name']), orig_path)
                for absent_path in item.get('absent_paths', []):
                    if os.path.isfile(absent_path):
                        os.remove(absent_path)
                restored.append(f"{item.get('browser_key')}({prof_name})")
            except Exception as e:
                errors.append(f'{k}: 恢复失败 ({e})')

        if not restored and errors:
            return False, '; '.join(errors)

        msg = f"已成功还原: {', '.join(restored)}"
        if errors:
            msg += f" (部分失败: {'; '.join(errors)})"
        return True, msg

    def delete_snapshot(self, snapshot_id: str) -> Tuple[bool, str]:
        sp_dir = os.path.join(self.backup_dir, snapshot_id)
        if not os.path.exists(sp_dir):
            return False, f"找不到快照 {snapshot_id}"
        try:
            shutil.rmtree(sp_dir, ignore_errors=False)
            return True, f"已成功删除快照 {snapshot_id}"
        except Exception as e:
            return False, f"删除快照失败: {e}"

    def delete_snapshots_batch(self, snapshot_ids: List[str]) -> Tuple[int, int]:
        success_count = 0
        fail_count = 0
        for sid in snapshot_ids:
            sp_dir = os.path.join(self.backup_dir, sid)
            if os.path.exists(sp_dir):
                try:
                    shutil.rmtree(sp_dir, ignore_errors=True)
                    success_count += 1
                except Exception:
                    fail_count += 1
        return success_count, fail_count

    def delete_all_snapshots(self) -> Tuple[bool, str]:
        if not os.path.exists(self.backup_dir):
            return True, "备份目录为空"
        try:
            count = 0
            for name in os.listdir(self.backup_dir):
                sp_dir = os.path.join(self.backup_dir, name)
                if os.path.isdir(sp_dir):
                    shutil.rmtree(sp_dir, ignore_errors=True)
                    count += 1
            return True, f"已清空全部 {count} 个历史备份快照"
        except Exception as e:
            return False, f"清空备份失败: {e}"

    def _prune_old_backups(self, keep_snapshot_id: Optional[str] = None):
        snapshots = self.list_snapshots()
        if not snapshots:
            return
        retained_id = keep_snapshot_id or snapshots[0]['id']
        backup_root = os.path.realpath(self.backup_dir)
        for snapshot in snapshots:
            if snapshot['id'] == retained_id:
                continue
            directory = snapshot['dir_path']
            resolved = os.path.realpath(directory)
            if resolved == backup_root or os.path.commonpath([backup_root, resolved]) != backup_root:
                raise ValueError(f'备份清理路径不在备份目录内: {directory}')
            shutil.rmtree(directory)
