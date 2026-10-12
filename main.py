import os
import sys
import ctypes
from core.desktop_integration import set_windows_app_identity

# Set a distinct taskbar group before the first Tk window is created.
set_windows_app_identity()

# Enable Windows High DPI scaling if available
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from ui.main_window import MainWindow

def main():
    app = MainWindow()
    app.mainloop()

if __name__ == '__main__':
    main()
