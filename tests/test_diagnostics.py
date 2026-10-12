from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from core.bookmark_engine import BookmarkEngine, BookmarkTree
from core.browser_detector import BrowserDetector
from core.diagnostics import create_app_logger, format_sync_failure


class DiagnosticsTests(unittest.TestCase):
    def test_failure_popup_names_target_and_actual_reason(self):
        text = format_sync_failure(0, [('Google Chrome (测试账号)', 'chrome.exe 后台进程仍在运行')], 'app.log')
        self.assertIn('Google Chrome (测试账号)', text)
        self.assertIn('chrome.exe 后台进程仍在运行', text)
        self.assertIn('app.log', text)

    def test_log_file_preserves_exception_after_logger_closes(self):
        with tempfile.TemporaryDirectory() as folder:
            logger, path = create_app_logger(folder)
            try:
                raise PermissionError('测试权限不足')
            except PermissionError:
                logger.exception('目标书签写入失败')
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)
            text = path.read_text(encoding='utf-8')
            self.assertIn('Traceback', text)
            self.assertIn('PermissionError: 测试权限不足', text)

    def test_close_waits_for_background_process_to_exit(self):
        detector = BrowserDetector()
        with patch.object(detector, 'get_running_process_names', side_effect=[{'chrome.exe'}, {'chrome.exe'}, set()]), \
                patch('core.browser_detector.subprocess.run', return_value=Mock(returncode=0, stdout='', stderr='')) as kill, \
                patch('core.browser_detector.time.sleep') as sleep:
            self.assertTrue(detector.close_browser('chrome.exe'))
            self.assertIn('/T', kill.call_args.args[0])
            sleep.assert_called_once_with(0.2)

    def test_close_retains_permission_failure_reason(self):
        detector = BrowserDetector()
        with patch.object(detector, 'get_running_process_names', return_value={'chrome.exe'}), \
                patch('core.browser_detector.subprocess.run', return_value=Mock(returncode=1, stdout='', stderr='Access is denied')), \
                patch('core.browser_detector.time.monotonic', side_effect=[0, 6]):
            self.assertFalse(detector.close_browser('chrome.exe'))
        self.assertIn('Access is denied', detector.last_close_error)
        self.assertIn('chrome.exe', detector.last_close_error)

    def test_failed_process_inspection_never_means_browser_is_closed(self):
        with patch('core.browser_detector.list_process_names', side_effect=OSError('Windows 进程快照失败')):
            with self.assertRaisesRegex(OSError, '无法检查浏览器后台进程'):
                BrowserDetector().get_running_process_names(strict=True)
            detector = BrowserDetector()
            self.assertFalse(detector.close_browser('chrome.exe'))
            self.assertIn('无法检查浏览器后台进程', detector.last_close_error)

    def test_chromium_write_preserves_file_and_system_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'Bookmarks')
            with patch('core.bookmark_engine.os.rename', side_effect=PermissionError('访问被拒绝')):
                with self.assertRaises(OSError) as error:
                    BookmarkEngine.write_chromium(BookmarkTree(), path, strict=True)
            self.assertIn(path, str(error.exception))
            self.assertIn('PermissionError', str(error.exception))
            self.assertIn('访问被拒绝', str(error.exception))

    def test_firefox_write_preserves_sqlite_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'places.sqlite'
            path.write_bytes(b'not a sqlite database')
            with self.assertRaises(OSError) as error:
                BookmarkEngine.write_firefox(BookmarkTree(), str(path), strict=True)
            self.assertIn('DatabaseError', str(error.exception))
            self.assertIn(str(path), str(error.exception))


if __name__ == '__main__':
    unittest.main()
