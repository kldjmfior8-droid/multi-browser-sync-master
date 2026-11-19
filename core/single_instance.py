"""One Windows instance shared by the source and packaged entry points."""
import ctypes
from ctypes import wintypes


INSTANCE_NAME = r'Local\MultiBrowserSyncMaster.Desktop'
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 0x102


class SingleInstance:
    def __init__(self, name=INSTANCE_NAME):
        self._api = ctypes.WinDLL('kernel32', use_last_error=True)
        signatures = {
            'CreateMutexW': ([ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE),
            'CreateEventW': ([ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE),
            'WaitForSingleObject': ([wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
            'SetEvent': ([wintypes.HANDLE], wintypes.BOOL),
            'ReleaseMutex': ([wintypes.HANDLE], wintypes.BOOL),
            'CloseHandle': ([wintypes.HANDLE], wintypes.BOOL),
        }
        for function, (args, result) in signatures.items():
            native = getattr(self._api, function)
            native.argtypes, native.restype = args, result
        self._mutex = None
        self._event = None
        self.is_primary = False
        try:
            # Create the notification endpoint before taking the lock, so a
            # second launch can notify us even while Tk is still starting up.
            self._event = self._api.CreateEventW(None, False, False, name + '.Show')
            if not self._event:
                raise ctypes.WinError(ctypes.get_last_error())
            self._mutex = self._api.CreateMutexW(None, False, name + '.Mutex')
            if not self._mutex:
                raise ctypes.WinError(ctypes.get_last_error())
            status = self._api.WaitForSingleObject(self._mutex, 0)
            if status in (WAIT_OBJECT_0, WAIT_ABANDONED):
                # Windows releases ownership automatically after a crash.
                self.is_primary = True
            elif status != WAIT_TIMEOUT:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            self.close()
            raise

    def request_show(self):
        if not self._api.SetEvent(self._event):
            raise ctypes.WinError(ctypes.get_last_error())

    def consume_show_request(self):
        status = self._api.WaitForSingleObject(self._event, 0)
        if status == WAIT_OBJECT_0:
            return True
        if status == WAIT_TIMEOUT:
            return False
        raise ctypes.WinError(ctypes.get_last_error())

    def watch_window(self, window):
        """Consume notifications on Tk's thread, independently of the tray."""
        def poll():
            if self.consume_show_request():
                desktop = getattr(window, 'desktop', None)
                if desktop is not None:
                    desktop.show_window()
                else:
                    window.deiconify()
                    window.state('normal')
                    window.lift()
                    window.focus_force()
            window.after(100, poll)

        window.after(100, poll)

    def close(self):
        if self._mutex is not None:
            if self.is_primary:
                self._api.ReleaseMutex(self._mutex)
            self._api.CloseHandle(self._mutex)
            self._mutex = None
        if self._event is not None:
            self._api.CloseHandle(self._event)
            self._event = None
        self.is_primary = False
