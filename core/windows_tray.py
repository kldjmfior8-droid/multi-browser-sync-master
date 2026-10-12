"""Give our tray icon its own persistent identity and check Shell registration."""
import ctypes

from pystray._win32 import Icon
from pystray._util import win32


# pystray 0.19.5 passes an unknown `hID` field, leaving uID at zero.
# Explorer then shares Python-hosted applications' visibility preferences.
TRAY_ICON_ID = 0x4D42534D


class WindowsTrayIcon(Icon):
    def _message(self, code, flags, **kwargs):
        data = win32.NOTIFYICONDATAW(
            cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW),
            hWnd=self._hwnd,
            uID=TRAY_ICON_ID,
            uFlags=flags,
            **kwargs,
        )
        accepted = win32.Shell_NotifyIcon(code, data)
        # pystray prepares the image with NIM_MODIFY before its first NIM_ADD.
        # That initial modify and deletion of an absent icon legitimately fail.
        must_succeed = code == win32.NIM_ADD or (
            code == win32.NIM_MODIFY and self.visible)
        if not accepted and must_succeed:
            # Shell_NotifyIcon does not promise a meaningful GetLastError.
            raise OSError(f'Windows 未接受托盘图标操作（操作编号 {code}）')
