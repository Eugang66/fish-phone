@echo off
REM Fish Phone - environment setup (cmd version)
REM
REM Usage:
REM     scripts\fish_env.cmd && python scripts\listen.py read <chat>
REM
REM Why .cmd instead of only .ps1:
REM     PowerShell default execution policy is Restricted, so dot-sourcing
REM     a .ps1 is refused. An AI tool call cannot change that policy.
REM     .cmd is not subject to execution policy.
REM
REM Why not setx:
REM     setx only affects NEW logins, not the current process.
REM     AI tool calls are fresh processes, so chain with && instead.

REM ---- device serial ----
if "%FISH_PHONE_SERIAL%"=="" set "FISH_PHONE_SERIAL=设备序列号"

REM ---- adb path ----
if "%FISH_PHONE_ADB%"=="" (
    if exist "C:\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=C:\platform-tools\adb.exe"
    ) else if exist "%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
    ) else if exist "C:\Users\用户X\.noir\tools\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=C:\Users\用户X\.noir\tools\platform-tools\adb.exe"
    ) else (
        set "FISH_PHONE_ADB=adb"
    )
)

REM ---- python path ----
REM Some environments do not have python on PATH, so `python scripts\xxx.py`
REM fails with "'python' is not recognized". Look in common places.
if "%FISH_PHONE_PYTHON%"=="" call :try_python "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "C:\Python312\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "C:\Python311\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

REM ---- UTF-8 output ----
set "PYTHONIOENCODING=utf-8"

REM ---- put adb on PATH (round-4 testing) ----
REM Setting FISH_PHONE_ADB is not enough: scripts call it through the variable,
REM but a bare `adb ...` (in docs, in cmd /c "... && adb ...", in by-hand
REM commands) only works if platform-tools is on PATH. Testers hit
REM     'adb' is not recognized as an internal or external command
REM after sourcing this file, which looks like a broken environment.
if not "%FISH_PHONE_ADB%"=="adb" for %%I in ("%FISH_PHONE_ADB%") do set "PATH=%%~dpI;%PATH%"

REM ---- adb server ----
REM frida-core does NOT start the adb server itself. It only enumerates an
REM already-running server. If the server is down, frida raises
REM     InvalidArgumentError: device not found
REM which points nowhere near the real cause. (Found in round-4 testing.)
REM Starting it here costs nothing and makes hook_final.py work in a clean env.
REM Silently ignored if adb is missing -- check_env.py will report that.
"%FISH_PHONE_ADB%" start-server >nul 2>&1

echo   FISH_PHONE_SERIAL = %FISH_PHONE_SERIAL%
echo   FISH_PHONE_ADB    = %FISH_PHONE_ADB%
if not "%FISH_PHONE_PYTHON%"=="" echo   PYTHON            = %FISH_PHONE_PYTHON%
goto :eof

:try_python
if exist "%~1" (
    set "FISH_PHONE_PYTHON=%~1"
    set "PATH=%~dp1;%PATH%"
)
goto :eof
