@echo off
setlocal
title WeChat Notify Server

rem 本脚本所在目录（末尾带反斜杠）
set "HERE=%~dp0"

rem Python：优先环境变量，其次 PATH 里的 python
if defined FISH_PHONE_PYTHON (
    set "PY=%FISH_PHONE_PYTHON%"
) else (
    set "PY=python"
)

rem 服务脚本与本 bat 同目录
set "SCRIPT=%HERE%wechat_notify_server.py"
set "WECHAT_NOTIFY_PORT=18790"

rem 检查 Python 能否调用
"%PY%" --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found: %PY%
    echo.
    echo   Install Python, or set FISH_PHONE_PYTHON to the full path:
    echo     set FISH_PHONE_PYTHON=C:\Path\To\python.exe
    pause
    exit /b 1
)

if not exist "%SCRIPT%" (
    echo [ERROR] Script not found: %SCRIPT%
    pause
    exit /b 1
)

:loop
echo.
echo ============================================================
echo  Starting WeChat notify server
echo ============================================================
"%PY%" -X utf8 "%SCRIPT%"
set "RC=%ERRORLEVEL%"

echo.
echo [Server exited with code %RC%]
if "%RC%"=="0" (
    echo Clean exit. Press Ctrl+C to close this window.
    pause
    exit /b 0
)
echo Restarting in 5 seconds. Close this window to stop.
timeout /t 5 /nobreak >nul
goto loop
