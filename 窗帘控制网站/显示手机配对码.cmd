@echo off
setlocal
chcp 65001 >nul
set "runtime=%LOCALAPPDATA%\CurtainControl\python-env\Scripts\pythonw.exe"
if not exist "%runtime%" (
    echo 未找到窗帘网关的运行环境，请先在连接窗帘的电脑上启动网关。
    pause
    exit /b 1
)
start "" "%runtime%" -B "%~dp0open_pairing.pyw"
