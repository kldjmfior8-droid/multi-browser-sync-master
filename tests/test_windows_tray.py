import unittest
from unittest.mock import patch

from core.windows_tray import TRAY_ICON_ID, WindowsTrayIcon
from pystray._util import win32


class WindowsTrayTests(unittest.TestCase):
    def setUp(self):
        self.icon = WindowsTrayIcon('test')
        self.icon._hwnd = 123

    def test_registration_uses_distinct_id_and_keeps_callback(self):
        with patch('core.windows_tray.win32.Shell_NotifyIcon', return_value=True) as notify:
            self.icon._message(win32.NIM_ADD, win32.NIF_MESSAGE, uCallbackMessage=win32.WM_NOTIFY)
        data = notify.call_args.args[1]
        self.assertEqual(data.uID, TRAY_ICON_ID)
        self.assertNotEqual(data.uID, 0)
        self.assertEqual(data.hWnd, 123)
        self.assertEqual(data.uCallbackMessage, win32.WM_NOTIFY)

    def test_registration_failure_is_reported(self):
        with patch('core.windows_tray.win32.Shell_NotifyIcon', return_value=False):
            with self.assertRaises(OSError):
                self.icon._message(win32.NIM_ADD, win32.NIF_ICON)

    def test_deleting_an_icon_already_removed_by_explorer_is_harmless(self):
        with patch('core.windows_tray.win32.Shell_NotifyIcon', return_value=False):
            self.icon._message(win32.NIM_DELETE, 0)

    def test_preparing_image_before_registration_is_harmless(self):
        with patch('core.windows_tray.win32.Shell_NotifyIcon', return_value=False):
            self.icon._message(win32.NIM_MODIFY, win32.NIF_ICON)

    def test_update_failure_of_visible_icon_is_reported(self):
        self.icon._visible = True
        with patch('core.windows_tray.win32.Shell_NotifyIcon', return_value=False):
            with self.assertRaises(OSError):
                self.icon._message(win32.NIM_MODIFY, win32.NIF_ICON)


if __name__ == '__main__':
    unittest.main()
