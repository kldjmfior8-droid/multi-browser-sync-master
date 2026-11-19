import sys
import ctypes
from core.single_instance import SingleInstance

def main():
    try:
        instance = SingleInstance()
    except OSError as error:
        ctypes.windll.user32.MessageBoxW(None, f'无法检查程序是否已运行：\n{error}', '启动失败', 0x10)
        return 1
    try:
        if not instance.is_primary:
            instance.request_show()
            return 0

        # Import the UI only after acquiring the lock: repeated launches must
        # not create a second window, tray icon, logger, or backup manager.
        from core.desktop_integration import set_windows_app_identity
        set_windows_app_identity()
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        from ui.main_window import MainWindow
        app = MainWindow()
        instance.watch_window(app)
        app.mainloop()
        return 0
    finally:
        instance.close()

if __name__ == '__main__':
    sys.exit(main())
