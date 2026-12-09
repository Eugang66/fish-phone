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

REM ---- adb path ----
REM (must come BEFORE the serial block: detecting the serial needs adb)
REM
REM Order matters: the FIRST hit wins, so put the most common first.
REM
REM ★ Never write an absolute path with a hardcoded user name here ★
REM   C:\Users\<someone>\... belongs to ONE machine. Baking it in makes
REM   the package unusable elsewhere (round-8 testing caught exactly this).
REM   Use %USERPROFILE% instead — it resolves on every machine.
if "%FISH_PHONE_ADB%"=="" (
    if exist "C:\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=C:\platform-tools\adb.exe"
    ) else if exist "%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
    ) else if exist "%USERPROFILE%\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=%USERPROFILE%\platform-tools\adb.exe"
    ) else if exist "%USERPROFILE%\.noir\tools\platform-tools\adb.exe" (
        set "FISH_PHONE_ADB=%USERPROFILE%\.noir\tools\platform-tools\adb.exe"
    ) else (
        set "FISH_PHONE_ADB=adb"
    )
)

REM ---- device serial ----
REM
REM Do NOT hardcode a serial here. A serial belongs to ONE phone on ONE
REM machine; baking it into the package makes the package unusable for
REM everyone else (and it silently targets the wrong device later).
REM
REM Resolution order:
REM   1. FISH_PHONE_SERIAL already set by the caller  -> use it
REM   2. exactly one device attached to adb           -> use it (auto)
REM   3. several devices attached                    -> leave it empty and
REM        let the script print which ones it found, so a human picks.
REM If you want to pin a device, set it yourself before calling:
REM     set FISH_PHONE_SERIAL=xxxx
REM
REM ★ The serial is NOT auto-detected in this file ★
REM
REM   It is detected in Python instead — `check_env.py --print-serial`
REM   prints the serial when exactly one device is attached.
REM
REM   Why not do it here with `for /f`? Because cmd's quoting rules
REM   for `for /f '...'` are a minefield:
REM     · `2^>nul` inside it → the loop silently produces NOTHING
REM       (no error, no output — the worst failure mode)
REM     · `2>nul` inside it → the parser dies
REM     · an absolute path with spaces → "filename syntax incorrect"
REM   Every one of these was hit while building this, and each one
REM   fails SILENTLY or with a message that points nowhere near the
REM   real cause.
REM
REM   So: this file guarantees the ADB PATH and the PYTHON PATH.
REM   The serial comes from FISH_PHONE_SERIAL, or from what
REM   check_env.py reports (it lists the devices it found and asks
REM   you to pick when there's more than one).
REM
REM   That split is also honest about who is better at what:
REM   cmd is good at setting variables; Python is good at parsing.

REM ---- python path ----
REM Some environments do not have python on PATH, so `python scripts\xxx.py`
REM fails with "'python' is not recognized". Look in common places.
if "%FISH_PHONE_PYTHON%"=="" call :try_python "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "C:\Python312\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "C:\Python311\python.exe"
if "%FISH_PHONE_PYTHON%"=="" call :try_python "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

REM ---- device serial (auto-detect) ----
REM
REM ★ Why there is NO detection here ★
REM
REM   cmd's `for /f '...'` quoting is a minefield. While building this
REM   (2026-12-09) every one of these was tried and every one fails
REM   SILENTLY or with a misleading error:
REM     · `2^>nul` inside it → loop produces NOTHING, no error
REM     · `2>nul` inside it  → parser dies
REM     · temp file + `set /p` → waits for keyboard input, session dies
REM     · absolute path with spaces → "filename syntax incorrect"
REM
REM   A silent failure here would be the worst possible outcome: the
REM   serial would silently point at the WRONG device (or none).
REM
REM   So the detection lives in Python: `check_env.py --print-serial`
REM   prints the serial when exactly ONE device is attached, exits
REM   non-zero otherwise. And check_env.py's normal output lists the
REM   candidates for you to pick from.
REM
REM   This file guarantees the ADB PATH and the PYTHON PATH. The serial
REM   comes from FISH_PHONE_SERIAL, or from check_env.py's guidance.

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
