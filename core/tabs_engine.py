import os
import re
import glob
import json
import time
import subprocess
import lz4.block
from typing import List, Dict, Any, Optional

class OpenTab:
    def __init__(self, title: str, url: str, browser_key: str = '', selected: bool = True):
        self.title = title.strip() or url
        self.url = url.strip()
        self.browser_key = browser_key
        self.selected = selected

    def to_dict(self) -> Dict[str, Any]:
        return {
            'title': self.title,
            'url': self.url,
            'browser_key': self.browser_key,
            'selected': self.selected
        }


class TabsEngine:
    @staticmethod
    def extract_firefox_tabs(profile_path: str) -> List[OpenTab]:
        tabs = []
        if not profile_path or not os.path.exists(profile_path):
            return tabs

        sess_dir = os.path.join(profile_path, 'sessionstore-backups')
        candidates = []
        if os.path.exists(sess_dir):
            for fname in os.listdir(sess_dir):
                if fname.endswith('.jsonlz4') or fname.endswith('.baklz4'):
                    candidates.append(os.path.join(sess_dir, fname))
        root_ss = os.path.join(profile_path, 'sessionstore.jsonlz4')
        if os.path.exists(root_ss):
            candidates.append(root_ss)

        # Sort candidates newest first
        candidates.sort(key=lambda f: os.path.getmtime(f) if os.path.exists(f) else 0, reverse=True)
        
        for fpath in candidates:
            try:
                with open(fpath, 'rb') as f:
                    magic = f.read(8)
                    if magic == b'mozLz40\0':
                        decomp = lz4.block.decompress(f.read())
                        data = json.loads(decomp.decode('utf-8'))
                        found_in_file = []
                        for win in data.get('windows', []):
                            for t in win.get('tabs', []):
                                entries = t.get('entries', [])
                                idx = t.get('index', 1) - 1
                                if 0 <= idx < len(entries):
                                    e = entries[idx]
                                    u = e.get('url', '')
                                    title = e.get('title', '')
                                    if u and not u.startswith('about:') and not u.startswith('chrome:'):
                                        found_in_file.append(OpenTab(title=title or u, url=u, browser_key='firefox'))
                        if found_in_file:
                            tabs = found_in_file
                            break
            except Exception:
                continue

        # Also check root sessionstore.jsonlz4
        if not tabs:
            root_ss = os.path.join(profile_path, 'sessionstore.jsonlz4')
            if os.path.exists(root_ss):
                try:
                    with open(root_ss, 'rb') as f:
                        magic = f.read(8)
                        if magic == b'mozLz40\0':
                            decomp = lz4.block.decompress(f.read())
                            data = json.loads(decomp.decode('utf-8'))
                            for win in data.get('windows', []):
                                for t in win.get('tabs', []):
                                    entries = t.get('entries', [])
                                    idx = t.get('index', 1) - 1
                                    if 0 <= idx < len(entries):
                                        e = entries[idx]
                                        u = e.get('url', '')
                                        title = e.get('title', '')
                                        if u and not u.startswith('about:'):
                                            tabs.append(OpenTab(title=title or u, url=u, browser_key='firefox'))
                except Exception:
                    pass

        return tabs

    @staticmethod
    def extract_chromium_tabs(user_data_path: str, profile_name: str = 'Default', browser_key: str = 'chromium') -> List[OpenTab]:
        tabs = []
        if not user_data_path or not os.path.exists(user_data_path):
            return tabs

        sess_dir = os.path.join(user_data_path, profile_name, 'Sessions')
        if not os.path.exists(sess_dir):
            return tabs

        # Look for Session_* and Tabs_* files
        files = glob.glob(os.path.join(sess_dir, 'Session_*')) + glob.glob(os.path.join(sess_dir, 'Tabs_*'))
        if not files:
            return tabs

        # Sort by modification time, newest first
        files.sort(key=os.path.getmtime, reverse=True)

        seen_urls = set()
        for fpath in files:
            try:
                with open(fpath, 'rb') as f:
                    data = f.read()
                    if not data.startswith(b'SNSS'):
                        continue
                    
                    # Pattern for URLs
                    matches = re.finditer(b'https?://[a-zA-Z0-9-._~:/?#\\[\\]@!$&\'()*+,;=%]+', data)
                    for m in matches:
                        raw_u = m.group(0).decode('utf-8', errors='ignore')
                        # Clean trailing garbage
                        clean_u = raw_u.rstrip('\'"<> \r\n\t')
                        
                        # Filter unwanted URLs
                        if clean_u in seen_urls:
                            continue
                        if any(clean_u.startswith(p) for p in ['chrome://', 'edge://', 'brave://', 'about:']):
                            continue
                        # Exclude image/asset direct links
                        if any(clean_u.lower().endswith(ext) for ext in ['.png', '.jpg', '.jpeg', '.gif', '.ico', '.css', '.js', '.svg', '.woff']):
                            continue

                        # Extract potential page title nearby in binary
                        # Titles in Chromium SNSS are UTF-16LE or UTF-8 nearby
                        start = max(0, m.start() - 150)
                        end = min(len(data), m.end() + 250)
                        window_bytes = data[start:end]
                        title = clean_u
                        
                        # Search for UTF-16LE strings with length > 2
                        try:
                            # Match ASCII or general wide characters in UTF-16LE
                            t_matches = re.findall(b'(?:[\x20-\x7e\x80-\xff]\x00){3,50}', window_bytes)
                            for tm in t_matches:
                                decoded = tm.decode('utf-16le', errors='ignore').strip()
                                if decoded and decoded != clean_u and not decoded.startswith('http'):
                                    title = decoded
                                    break
                        except Exception:
                            pass

                        seen_urls.add(clean_u)
                        tabs.append(OpenTab(title=title, url=clean_u, browser_key=browser_key))
            except Exception:
                continue

            if len(tabs) >= 1:
                # Successfully retrieved tabs from the latest valid session file
                break

        return tabs

    @staticmethod
    def get_open_tabs(browser_info, profile_id: Optional[str] = None) -> List[OpenTab]:
        if not browser_info:
            return []

        # Find target profile
        target_profile = None
        if profile_id:
            for p in browser_info.profiles:
                if p.get('id') == profile_id:
                    target_profile = p
                    break
        if not target_profile:
            target_profile = browser_info.active_profile

        if not target_profile:
            return []

        if browser_info.key == 'firefox':
            prof_path = target_profile.get('path', '')
            return TabsEngine.extract_firefox_tabs(prof_path)
        else:
            data_path = browser_info.user_data_path
            prof_id = target_profile.get('id', 'Default')
            return TabsEngine.extract_chromium_tabs(data_path, prof_id, browser_info.key)

    @staticmethod
    def launch_tabs_in_browser(exe_path: str, tabs: List[OpenTab], profile_id: Optional[str] = None) -> bool:
        if not exe_path or not os.path.exists(exe_path) or not tabs:
            return False

        urls = [t.url for t in tabs if t.selected and t.url]
        if not urls:
            return False

        # Windows command line limit is 8191 chars.
        # Batch URLs if needed.
        batch = []
        batch_len = len(exe_path) + 10
        batches = []

        for u in urls:
            if batch_len + len(u) + 3 > 7500:
                batches.append(batch)
                batch = [u]
                batch_len = len(exe_path) + len(u) + 10
            else:
                batch.append(u)
                batch_len += len(u) + 3
        if batch:
            batches.append(batch)

        success = True
        for b in batches:
            try:
                cmd = [exe_path]
                if profile_id:
                    cmd.append(f'--profile-directory={profile_id}')
                cmd.extend(b)
                subprocess.Popen(cmd)
                time.sleep(0.5)
            except Exception:
                success = False
        return success

    @staticmethod
    def save_tabs_as_bookmark_folder(browser_info, tabs: List[OpenTab], profile_id: Optional[str] = None, folder_name: Optional[str] = None) -> bool:
        """Saves current open tabs as a dedicated bookmark folder in target browser profile"""
        from core.bookmark_engine import BookmarkEngine, BookmarkNode

        urls = [t for t in tabs if t.selected and t.url]
        if not urls:
            return False

        if not folder_name:
            date_str = time.strftime('%Y-%m-%d %H:%M')
            folder_name = f'📂 同步标签组 [{browser_info.display_name} - {date_str}]'

        # Read target browser bookmarks
        tree = BookmarkEngine.read_tree_from_browser(browser_info, profile_id=profile_id)

        # Create new folder under toolbar
        session_folder = BookmarkNode(folder_name, 'folder')
        for t in urls:
            session_folder.add_child(BookmarkNode(t.title, 'url', t.url))

        # Insert at the beginning of toolbar
        tree.toolbar.children.insert(0, session_folder)

        # Save back
        return BookmarkEngine.write_tree_to_browser(tree, browser_info, profile_id=profile_id, mode='overwrite')

    @staticmethod
    def generate_tabs_launchpad_html(tabs: List[OpenTab], source_name: str, output_path: str) -> str:
        """Generates an HTML dashboard page that allows 1-click opening all tabs"""
        urls = [t for t in tabs if t.selected and t.url]
        date_str = time.strftime('%Y-%m-%d %H:%M:%S')

        items_html = []
        for idx, t in enumerate(urls):
            items_html.append(f'''
            <li class="tab-item">
                <span class="index">{idx + 1}</span>
                <div class="info">
                    <a href="{t.url}" target="_blank" class="title">{t.title}</a>
                    <span class="url">{t.url}</span>
                </div>
                <a href="{t.url}" target="_blank" class="open-btn">打开</a>
            </li>
            ''')

        urls_json = json.dumps([t.url for t in urls])

        html_content = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>已同步网页标签页 - 来自 {source_name}</title>
    <style>
        :root {{
            --bg: #0f172a;
            --card: #1e293b;
            --accent: #3b82f6;
            --accent-hover: #2563eb;
            --text: #f8fafc;
            --text-muted: #94a3b8;
            --border: #334155;
            --success: #10b981;
        }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: var(--bg);
            color: var(--text);
            margin: 0;
            padding: 2rem;
            display: flex;
            justify-content: center;
        }}
        .container {{
            width: 100%;
            max-width: 900px;
        }}
        .header {{
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 1.5rem;
            margin-bottom: 1.5rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.3);
        }}
        .header-title h1 {{
            margin: 0 0 0.5rem 0;
            font-size: 1.5rem;
        }}
        .header-title p {{
            margin: 0;
            color: var(--text-muted);
            font-size: 0.9rem;
        }}
        .btn-launch {{
            background: linear-gradient(135deg, #3b82f6, #6366f1);
            color: white;
            border: none;
            padding: 0.75rem 1.5rem;
            border-radius: 8px;
            font-size: 1rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s;
            box-shadow: 0 4px 12px rgba(59, 130, 246, 0.4);
        }}
        .btn-launch:hover {{
            transform: translateY(-2px);
            box-shadow: 0 6px 16px rgba(59, 130, 246, 0.6);
        }}
        .tab-list {{
            list-style: none;
            padding: 0;
            margin: 0;
            display: flex;
            flex-direction: column;
            gap: 0.75rem;
        }}
        .tab-item {{
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem;
            display: flex;
            align-items: center;
            gap: 1rem;
            transition: border-color 0.2s;
        }}
        .tab-item:hover {{
            border-color: var(--accent);
        }}
        .index {{
            background: #334155;
            color: var(--text-muted);
            width: 28px;
            height: 28px;
            display: flex;
            align-items: center;
            justify-content: center;
            border-radius: 6px;
            font-size: 0.85rem;
            font-weight: bold;
        }}
        .info {{
            flex: 1;
            min-width: 0;
        }}
        .title {{
            display: block;
            color: var(--text);
            text-decoration: none;
            font-weight: 500;
            font-size: 1rem;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            margin-bottom: 0.25rem;
        }}
        .title:hover {{
            color: var(--accent);
        }}
        .url {{
            display: block;
            color: var(--text-muted);
            font-size: 0.8rem;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}
        .open-btn {{
            color: var(--accent);
            text-decoration: none;
            border: 1px solid var(--accent);
            padding: 0.4rem 0.8rem;
            border-radius: 6px;
            font-size: 0.85rem;
            transition: all 0.2s;
        }}
        .open-btn:hover {{
            background: var(--accent);
            color: white;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div class="header-title">
                <h1>🌐 已同步网页标签 ({len(urls)} 个)</h1>
                <p>来源浏览器: <strong>{source_name}</strong> | 同步时间: {date_str}</p>
            </div>
            <button class="btn-launch" onclick="openAllTabs()">🚀 一键全部打开</button>
        </div>
        <ul class="tab-list">
            {''.join(items_html)}
        </ul>
    </div>
    <script>
        const urls = {urls_json};
        function openAllTabs() {{
            urls.forEach(url => {{
                window.open(url, '_blank');
            }});
        }}
    </script>
</body>
</html>
'''
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
        return output_path
