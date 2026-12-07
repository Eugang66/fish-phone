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

rem ---- adb reverse（best effort）----
rem
rem 手机把通知 POST 到 http://127.0.0.1:18790/ ，这个 127.0.0.1 是手机自己的
rem 回环地址，必须靠 adb reverse 才能转发到 PC。用 LAN IP 会因为 DHCP 变化、
rem 防火墙、AP 隔离随时失效（实测踩过：手机 ping 不通 PC，但 USB 一直连着）。
rem
rem 为什么要在这里做：adb reverse 是 adb server 侧的状态。
rem server 一重启（adb kill-server、USB 重插、工具调用各自拉起 daemon），
rem 映射就没了，而现象是「手机推不过来」，很难联想到 reverse。
rem 这次失败不要紧（可能没连手机），服务端仍然可以在本机自测。

rem 先加载 fish_env.cmd 拿到 adb 路径（它也会把 platform-tools 加进 PATH）。
rem 不加载的话，裸 "adb" 在干净的 cmd 里是找不到的 —— 实测过。
if not defined FISH_PHONE_ADB if exist "%HERE%..\fish_env.cmd" (
    call "%HERE%..\fish_env.cmd" >nul 2>&1
)
set "FISH_PHONE_ADB_LOCAL=%FISH_PHONE_ADB%"
if not defined FISH_PHONE_ADB_LOCAL set "FISH_PHONE_ADB_LOCAL=adb"
echo.
echo [reverse] mapping phone 127.0.0.1:%WECHAT_NOTIFY_PORT% -^> PC
"%FISH_PHONE_ADB_LOCAL%" reverse tcp:%WECHAT_NOTIFY_PORT% tcp:%WECHAT_NOTIFY_PORT% >nul 2>&1
if errorlevel 1 (
    echo [reverse] FAILED - phone not connected, or adb missing.
    echo           The server still runs, but the phone cannot push to it.
    echo           Fix: connect USB, then run
    echo             adb reverse tcp:%WECHAT_NOTIFY_PORT% tcp:%WECHAT_NOTIFY_PORT%
) else (
    echo [reverse] OK. If adb server restarts you must redo this -
    echo           same command: adb reverse tcp:%WECHAT_NOTIFY_PORT% tcp:%WECHAT_NOTIFY_PORT%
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
