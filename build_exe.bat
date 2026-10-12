@echo off
chcp 65001 >nul
title 打包独立免安装版 EXE (Multi-Browser Sync Master)
cd /d "%~dp0"

echo ========================================================
echo   正在准备打包: 多浏览器标签与书签一键同步大师 (单文件 EXE)
echo ========================================================
echo.

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python 环境，无法执行打包！
    pause
    exit /b 1
)

echo [1/3] 正在检查打包工具与运行依赖...
python -c "import PyInstaller" >nul 2>nul
if %errorlevel% neq 0 (
    echo [提示] 正在安装 PyInstaller 打包引擎...
    python -m pip install pyinstaller
)

python -c "import customtkinter, lz4, PIL, pystray" >nul 2>nul
if %errorlevel% neq 0 (
    echo [提示] 正在安装核心运行依赖 (customtkinter, lz4, Pillow, pystray)...
    python -m pip install -r requirements.txt
)

echo.
echo [2/3] 正在执行全量打包编译 (将 Python 运行时与所有依赖封装为单个 EXE)...
echo 请稍候，大约需要 30~60 秒...
echo.

python -m PyInstaller --noconfirm --clean "多浏览器一键同步大师.spec"

if %errorlevel% neq 0 (
    echo.
    echo ========================================================
    echo [错误] 打包过程中出现错误，请检查上方日志。
    echo ========================================================
    pause
    exit /b 1
)

echo.
echo ========================================================
echo [3/3] 打包完成！
echo 独立可执行程序已生成至: "%~dp0dist\多浏览器一键同步大师.exe"
echo.
echo 该 EXE 为独立便携版，可在任何没有安装 Python 的 Win10/11 电脑上直接双击运行！
echo ========================================================
echo.

if exist "dist" (
    explorer "dist"
)

pause
exit /b 0
