import os
import json
import glob
import winreg
import sqlite3
import shutil
import tempfile
import configparser
import subprocess
import time
from typing import Dict, List, Optional, Any
from core.bookmark_engine import BookmarkEngine
from core.windows_processes import list_process_names

class BrowserInfo:
    def __init__(self, key: str, display_name: str, exe_name: str):
        self.key = key  # 'edge', 'chrome', 'brave', 'firefox'
        self.display_name = display_name
        self.exe_name = exe_name
        self.installed = False
        self.exe_path: Optional[str] = None
        self.user_data_path: Optional[str] = None
        self.profiles: List[Dict[str, Any]] = []
        self.active_profile_id: str = "Default"
        self.is_running = False

    @property
    def active_profile(self) -> Optional[Dict[str, Any]]:
        for p in self.profiles:
            if p.get('id') == self.active_profile_id:
                return p
        return self.profiles[0] if self.profiles else None

    @property
    def bookmark_count(self) -> int:
        prof = self.active_profile
        return prof.get('bookmark_count', 0) if prof else 0

    def to_dict(self):
        return {
            'key': self.key,
            'name': self.display_name,
            'installed': self.installed,
            'exe_path': self.exe_path,
            'user_data_path': self.user_data_path,
            'profiles': self.profiles,
            'active_profile_id': self.active_profile_id,
            'is_running': self.is_running,
            'bookmark_count': self.bookmark_count,
        }

class BrowserDetector:
    def __init__(self):
        self.local_appdata = os.environ.get('LOCALAPPDATA', '')
        self.appdata = os.environ.get('APPDATA', '')
        self.program_files = os.environ.get('ProgramFiles', 'C:\\Program Files')
        self.program_files_x86 = os.environ.get('ProgramFiles(x86)', 'C:\\Program Files (x86)')
        
        self.definitions = {
            'edge': {
                'name': 'Microsoft Edge',
                'exe': 'msedge.exe',
                'data_dir': os.path.join(self.local_appdata, 'Microsoft', 'Edge', 'User Data'),
                'type': 'chromium',
                'fallback_exes': [
                    os.path.join(self.program_files_x86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
                    os.path.join(self.program_files, 'Microsoft', 'Edge', 'Application', 'msedge.exe')
                ]
            },
            'chrome': {
                'name': 'Google Chrome',
                'exe': 'chrome.exe',
                'data_dir': os.path.join(self.local_appdata, 'Google', 'Chrome', 'User Data'),
                'type': 'chromium',
                'fallback_exes': [
                    os.path.join(self.program_files, 'Google', 'Chrome', 'Application', 'chrome.exe'),
                    os.path.join(self.program_files_x86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
                    os.path.join(self.local_appdata, 'Google', 'Chrome', 'Application', 'chrome.exe')
                ]
            },
            'brave': {
                'name': 'Brave Browser',
                'exe': 'brave.exe',
                'data_dir': os.path.join(self.local_appdata, 'BraveSoftware', 'Brave-Browser', 'User Data'),
                'type': 'chromium',
                'fallback_exes': [
                    os.path.join(self.program_files, 'BraveSoftware', 'Brave-Browser', 'Application', 'brave.exe'),
                    os.path.join(self.program_files_x86, 'BraveSoftware', 'Brave-Browser', 'Application', 'brave.exe'),
                    os.path.join(self.local_appdata, 'BraveSoftware', 'Brave-Browser', 'Application', 'brave.exe')
                ]
            },
            'firefox': {
                'name': 'Mozilla Firefox',
                'exe': 'firefox.exe',
                'data_dir': os.path.join(self.appdata, 'Mozilla', 'Firefox'),
                'type': 'firefox',
                'fallback_exes': [
                    os.path.join(self.program_files, 'Mozilla Firefox', 'firefox.exe'),
                    os.path.join(self.program_files_x86, 'Mozilla Firefox', 'firefox.exe'),
                    'D:\\Program Files\\mozilla firefox\\firefox.exe'
                ]
            }
        }

    def find_exe_from_registry(self, exe_name: str) -> Optional[str]:
        for root in [winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER]:
            try:
                sub = f'SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\{exe_name}'
                with winreg.OpenKey(root, sub) as key:
                    val, _ = winreg.QueryValueEx(key, '')
                    if val and os.path.exists(val):
                        return val
            except Exception:
                pass
        return None

    def get_running_process_names(self, strict: bool = False) -> set:
        try:
            return list_process_names()
        except Exception as error:
            if strict:
                raise OSError(f'无法检查浏览器后台进程: {error}') from error
            return set()

    def count_chromium_bookmarks(self, bookmarks_file: str) -> int:
        if not os.path.exists(bookmarks_file):
            return 0
        try:
            with open(bookmarks_file, 'r', encoding='utf-8', errors='ignore') as f:
                data = json.load(f)
            roots = data.get('roots', {})
            def count_node(node):
                if not isinstance(node, dict): return 0
                c = 1 if node.get('type') == 'url' else 0
                for ch in node.get('children', []):
                    c += count_node(ch)
                return c
            return sum(count_node(r) for r in roots.values())
        except Exception:
            return 0

    def count_firefox_bookmarks(self, places_file: str) -> int:
        if not os.path.exists(places_file):
            return 0

        # Method 1: Direct read-only URI connection (reads places.sqlite + places.sqlite-wal in real-time)
        try:
            conn = sqlite3.connect(f"file:{places_file}?mode=ro", uri=True, timeout=2.0)
            cur = conn.cursor()
            cur.execute('SELECT COUNT(*) FROM moz_bookmarks WHERE fk IS NOT NULL AND parent > 1')
            cnt = cur.fetchone()[0]
            conn.close()
            return cnt
        except Exception:
            pass

        # Method 2: Fallback copy of both places.sqlite AND places.sqlite-wal / -shm to temp dir
        tmp_dir = None
        try:
            tmp_dir = tempfile.mkdtemp()
            tmp_db = os.path.join(tmp_dir, 'places.sqlite')
            shutil.copy2(places_file, tmp_db)
            wal_file = places_file + '-wal'
            shm_file = places_file + '-shm'
            if os.path.exists(wal_file):
                shutil.copy2(wal_file, os.path.join(tmp_dir, 'places.sqlite-wal'))
            if os.path.exists(shm_file):
                shutil.copy2(shm_file, os.path.join(tmp_dir, 'places.sqlite-shm'))

            conn = sqlite3.connect(tmp_db)
            cur = conn.cursor()
            cur.execute('SELECT COUNT(*) FROM moz_bookmarks WHERE fk IS NOT NULL AND parent > 1')
            cnt = cur.fetchone()[0]
            conn.close()
            return cnt
        except Exception:
            return 0
        finally:
            if tmp_dir and os.path.exists(tmp_dir):
                shutil.rmtree(tmp_dir, ignore_errors=True)

    def scan_chromium_profiles(self, user_data_dir: str) -> List[Dict[str, Any]]:
        profiles = []
        if not os.path.exists(user_data_dir):
            return profiles

        # 1. Read Local State for rich account and profile metadata
        info_cache = {}
        last_used_profile = "Default"
        ls_path = os.path.join(user_data_dir, 'Local State')
        if os.path.exists(ls_path):
            try:
                with open(ls_path, 'r', encoding='utf-8', errors='ignore') as f:
                    ls_data = json.load(f)
                    info_cache = ls_data.get('profile', {}).get('info_cache', {})
                    last_used_profile = ls_data.get('profile', {}).get('last_used', 'Default')
            except Exception:
                pass

        # 2. Enumerate profile directories
        candidate_dirs = ['Default']
        try:
            for item in os.listdir(user_data_dir):
                if (item.startswith('Profile ') or item == 'Guest Profile') and os.path.isdir(os.path.join(user_data_dir, item)):
                    if item not in candidate_dirs:
                        candidate_dirs.append(item)
        except Exception:
            pass

        for pdir in candidate_dirs:
            full_path = os.path.join(user_data_dir, pdir)
            if not os.path.isdir(full_path):
                continue
            
            cache_info = info_cache.get(pdir, {})
            account_name = cache_info.get('name', '')
            user_name = cache_info.get('user_name', '') # email
            gaia_name = cache_info.get('gaia_name', '')

            # Fallback to Preferences if Local State didn't have name
            pref_file = os.path.join(full_path, 'Preferences')
            if not account_name and os.path.exists(pref_file):
                try:
                    with open(pref_file, 'r', encoding='utf-8', errors='ignore') as f:
                        pref = json.load(f)
                    account_name = pref.get('profile', {}).get('name', '')
                except Exception:
                    pass

            bm_file = os.path.join(full_path, 'Bookmarks')
            bm_count = BookmarkEngine.read_chromium_profile(bm_file).total_urls()

            # Build human friendly display label
            base_title = account_name or ('默认配置' if pdir == 'Default' else pdir)
            if user_name:
                display_label = f"{base_title} ({user_name}) - [{bm_count:,}书签]"
            elif gaia_name:
                display_label = f"{base_title} ({gaia_name}) - [{bm_count:,}书签]"
            else:
                display_label = f"{base_title} ({pdir}) - [{bm_count:,}书签]"

            profiles.append({
                'id': pdir,
                'name': base_title,
                'email': user_name,
                'display_label': display_label,
                'path': full_path,
                'bookmarks_path': bm_file,
                'account_bookmarks_path': os.path.join(full_path, 'AccountBookmarks'),
                'bookmark_count': bm_count,
                'is_last_used': (pdir == last_used_profile)
            })

        # Sort so profiles with more bookmarks or last_used come first
        profiles.sort(key=lambda x: (not x.get('is_last_used', False), -x.get('bookmark_count', 0)))
        return profiles

    def scan_firefox_profiles(self, firefox_dir: str) -> List[Dict[str, Any]]:
        profiles = []
        profiles_ini = os.path.join(firefox_dir, 'profiles.ini')
        if not os.path.exists(profiles_ini):
            return profiles
        
        config = configparser.ConfigParser()
        try:
            config.read(profiles_ini, encoding='utf-8')
        except Exception:
            try:
                config.read(profiles_ini, encoding='gbk')
            except Exception:
                return profiles
            
        default_path = None
        for section in config.sections():
            if section.startswith('Install') and config.has_option(section, 'Default'):
                default_path = config.get(section, 'Default')
                break
                
        for section in config.sections():
            if section.startswith('Profile'):
                p_name = config.get(section, 'Name', fallback='Default')
                p_path = config.get(section, 'Path', fallback='')
                is_rel = config.getint(section, 'IsRelative', fallback=1)
                is_def = config.getint(section, 'Default', fallback=0)
                
                norm_rel_path = p_path.replace('/', os.sep)
                full_path = os.path.join(firefox_dir, norm_rel_path) if is_rel else p_path
                if not os.path.isdir(full_path):
                    continue
                places_path = os.path.join(full_path, 'places.sqlite')
                bm_count = self.count_firefox_bookmarks(places_path)
                
                is_active_default = (default_path and default_path in (p_path, norm_rel_path)) or (is_def == 1)
                
                tag = " (默认账号)" if is_active_default else ""
                display_label = f"{p_name}{tag} - [{bm_count:,}书签]"

                profiles.append({
                    'id': os.path.basename(full_path),
                    'name': p_name,
                    'email': '',
                    'display_label': display_label,
                    'path': full_path,
                    'bookmarks_path': places_path,
                    'bookmark_count': bm_count,
                    'is_default': bool(is_active_default)
                })
        profiles.sort(key=lambda x: (not x.get('is_default', False), -x.get('bookmark_count', 0)))
        return profiles

    def detect_all(self) -> Dict[str, BrowserInfo]:
        running_set = self.get_running_process_names()
        results = {}
        
        for key, defs in self.definitions.items():
            binfo = BrowserInfo(key, defs['name'], defs['exe'])
            
            # 1. Find Executable
            exe = self.find_exe_from_registry(defs['exe'])
            if not exe:
                for cand in defs['fallback_exes']:
                    if os.path.exists(cand):
                        exe = cand
                        break
            binfo.exe_path = exe
            
            # 2. Check Data Directory
            data_dir = defs['data_dir']
            binfo.user_data_path = data_dir if os.path.exists(data_dir) else None
            
            # Mark installed if exe or data dir exists
            binfo.installed = bool(binfo.exe_path or binfo.user_data_path)
            
            # 3. Check Running
            binfo.is_running = (defs['exe'].lower() in running_set)
            
            # 4. Scan Profiles
            if defs['type'] == 'chromium' and binfo.user_data_path:
                binfo.profiles = self.scan_chromium_profiles(binfo.user_data_path)
            elif defs['type'] == 'firefox' and binfo.user_data_path:
                binfo.profiles = self.scan_firefox_profiles(binfo.user_data_path)
                
            if binfo.profiles:
                binfo.active_profile_id = binfo.profiles[0]['id']
            
            results[key] = binfo
            
        return results

    def close_browser(self, exe_name: str) -> bool:
        self.last_close_error = ''
        try:
            if exe_name.lower() not in self.get_running_process_names(strict=True):
                return True
            result = subprocess.run(['taskkill', '/F', '/T', '/IM', exe_name],
                                    capture_output=True, text=True, errors='replace', timeout=5,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            deadline = time.monotonic() + 5
            while True:
                if exe_name.lower() not in self.get_running_process_names(strict=True):
                    return True
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.2)
            self.last_close_error = f'{exe_name} 后台进程仍在运行或被其他程序重新启动'
            if result.returncode != 0:
                self.last_close_error += '\n' + (result.stderr.strip() or result.stdout.strip() or
                                                 f'taskkill 返回 {result.returncode}')
            return False
        except Exception as error:
            self.last_close_error = f'{type(error).__name__}: {error}'
            return False

    def launch_browser(self, exe_path: str, urls: Optional[List[str]] = None, profile_id: Optional[str] = None) -> bool:
        if not exe_path or not os.path.exists(exe_path):
            return False
        try:
            cmd = [exe_path]
            if profile_id:
                cmd.append(f'--profile-directory={profile_id}')
            if urls:
                cmd.extend(urls)
            subprocess.Popen(cmd)
            return True
        except Exception:
            return False
