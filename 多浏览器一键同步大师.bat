@echo off
chcp 65001 >nul
title 多浏览器标签与书签一键同步工具
cd /d "%~dp0"

echo ========================================================
echo   多浏览器标签与书签一键同步工具 (Multi-Browser Sync)
echo ========================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python 环境，请先安装 Python 3.8+ 并添加至 PATH。
    pause
    exit /b 1
)

echo [1/2] 正在检查依赖组件...
python -c "import customtkinter, lz4, PIL, pystray" >nul 2>nul
if %errorlevel% neq 0 (
    echo [提示] 正在安装必要依赖 (customtkinter, lz4, Pillow, pystray)...
    python -m pip install -r requirements.txt
)

echo [2/2] 正在启动桌面图形界面...
start pythonw main.py

exit /b 0
