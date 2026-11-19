"""Windows identity and tray lifecycle; all window actions stay on Tk's thread."""
import ctypes
from pathlib import Path
from queue import Empty, Queue
import sys
import threading

from PIL import Image
import pystray

from core.windows_tray import WindowsTrayIcon


APP_ID = 'MultiBrowserSyncMaster.Desktop'
APP_NAME = '多浏览器一键同步大师'
APP_VERSION = '1.2.8'


def resource_path(name):
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
    return base / 'assets' / name


def set_windows_app_identity():
    if sys.platform == 'win32':
        shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        set_id = shell32.SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [ctypes.c_wchar_p]
        set_id.restype = ctypes.c_long
        result = set_id(APP_ID)
        if result != 0:
            raise OSError(f'无法设置任务栏应用标识: HRESULT {result:#x}')


class DesktopIntegration:
    def __init__(self, window, on_exit):
        self.window = window
        self.on_exit = on_exit
        self.commands = Queue()
        self.ready = threading.Event()
        self.stopped = False
        self.icon = None
        self.poll_id = None

    def start(self):
        # CTk.iconbitmap also prevents its delayed default icon from replacing ours.
        self.window.iconbitmap(str(resource_path('app.ico')))
        with Image.open(resource_path('app.png')) as image:
            tray_image = image.convert('RGBA').copy()
        self.icon = WindowsTrayIcon(
            APP_ID, tray_image, f'{APP_NAME} v{APP_VERSION}',
            menu=pystray.Menu(
                pystray.MenuItem('显示主窗口', self._enqueue_show, default=True),
                pystray.MenuItem('隐藏到托盘', self._enqueue_hide),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem('退出程序', self._enqueue_exit),
            ),
        )
        self.poll_id = self.window.after(100, self._poll)
        self.icon.run_detached(setup=self._setup)

    def _setup(self, icon):
        try:
            if self.stopped:
                icon.stop()
                return
            icon.visible = True
            if self.stopped:
                icon.stop()
                return
            self.ready.set()
            self.commands.put('ready')
        except Exception as error:
            self.commands.put(('error', str(error)))

    def _enqueue_show(self, icon=None, item=None):
        self.commands.put('show')

    def _enqueue_hide(self, icon=None, item=None):
        self.commands.put('hide')

    def _enqueue_exit(self, icon=None, item=None):
        self.commands.put('exit')

    def _poll(self):
        self.poll_id = None
        if self.stopped:
            return
        for _ in range(20):
            try:
                command = self.commands.get_nowait()
            except Empty:
                break
            if command == 'show':
                self.show_window()
            elif command == 'hide':
                self.hide_window()
            elif command == 'exit':
                self.on_exit()
                if self.stopped:
                    return
            elif command == 'ready':
                self.window.log('托盘已启用：若右下角未显示，请点“^”查看隐藏图标。关闭窗口可收起到托盘，右键图标可退出程序。')
            elif isinstance(command, tuple) and command[0] == 'error':
                self.window.log(f'❌ 托盘图标启动失败: {command[1]}')
        if not self.stopped:
            self.poll_id = self.window.after(100, self._poll)

    def show_window(self):
        self.window.deiconify()
        self.window.state('normal')
        self.window.lift()
        self.window.focus_force()

    def hide_window(self):
        if self.ready.is_set():
            self.window.withdraw()
        else:
            # Never leave an invisible application without a working tray icon.
            self.window.iconify()

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        self.ready.clear()
        if self.poll_id is not None:
            self.window.after_cancel(self.poll_id)
            self.poll_id = None
        if self.icon is not None:
            if self.icon.visible:
                self.icon.visible = False
            self.icon.stop()
