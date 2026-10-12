import unittest
from unittest.mock import Mock, patch

from core.browser_detector import BrowserDetector
from core.windows_processes import INVALID_HANDLE_VALUE, list_process_names


class WindowsProcessTests(unittest.TestCase):
    def kernel(self, names=('Chrome.EXE', '示例.exe')):
        kernel = Mock()
        kernel.CreateToolhelp32Snapshot.return_value = 123
        remaining = iter(names)
        def advance(snapshot, entry):
            try:
                entry._obj.szExeFile = next(remaining)
                return True
            except StopIteration:
                return False
        kernel.Process32FirstW.side_effect = advance
        kernel.Process32NextW.side_effect = advance
        return kernel

    def test_enumerates_unicode_names_and_closes_snapshot(self):
        kernel = self.kernel()
        with patch('core.windows_processes.ctypes.WinDLL', return_value=kernel), \
                patch('core.windows_processes.ctypes.get_last_error', return_value=18):
            self.assertEqual(list_process_names(), {'chrome.exe', '示例.exe'})
        kernel.CloseHandle.assert_called_once_with(123)

    def test_enumeration_error_never_returns_partial_list(self):
        kernel = self.kernel(('Chrome.EXE',))
        with patch('core.windows_processes.ctypes.WinDLL', return_value=kernel), \
                patch('core.windows_processes.ctypes.get_last_error', return_value=5):
            with self.assertRaises(OSError):
                list_process_names()
        kernel.CloseHandle.assert_called_once_with(123)

    def test_snapshot_failure_propagates_system_error(self):
        kernel = self.kernel()
        kernel.CreateToolhelp32Snapshot.return_value = INVALID_HANDLE_VALUE
        with patch('core.windows_processes.ctypes.WinDLL', return_value=kernel), \
                patch('core.windows_processes.ctypes.get_last_error', return_value=5):
            with self.assertRaises(OSError) as error:
                list_process_names()
        self.assertEqual(error.exception.winerror, 5)
        kernel.CloseHandle.assert_not_called()

    def test_snapshot_retries_transient_failure(self):
        kernel = self.kernel()
        kernel.CreateToolhelp32Snapshot.side_effect = [INVALID_HANDLE_VALUE, 123]
        with patch('core.windows_processes.ctypes.WinDLL', return_value=kernel), \
                patch('core.windows_processes.ctypes.get_last_error', side_effect=[24, 18]):
            self.assertIn('chrome.exe', list_process_names())
        self.assertEqual(kernel.CreateToolhelp32Snapshot.call_count, 2)
        kernel.CloseHandle.assert_called_once_with(123)

    def test_tasklist_timeout_cannot_affect_native_detection(self):
        with patch('core.browser_detector.list_process_names', return_value={'chrome.exe'}), \
                patch('core.browser_detector.subprocess.run', side_effect=AssertionError('tasklist must not be called')) as command:
            self.assertEqual(BrowserDetector().get_running_process_names(strict=True), {'chrome.exe'})
        command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
