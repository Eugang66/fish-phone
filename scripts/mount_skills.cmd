@echo off
REM Fish Phone - mount skills into DSH
REM
REM Usage:
REM     scripts\mount_skills.cmd            link (default, recommended)
REM     scripts\mount_skills.cmd copy       copy instead of linking
REM     scripts\mount_skills.cmd status     show current state only
REM
REM Why symlink by default:
REM     Copying gives you a snapshot. When the repo's SKILL.md is fixed,
REM     the mounted copy stays stale and you silently keep loading old
REM     guidance. The second-round tester hit exactly this:
REM         "I fixed skills/04, but my session still loads the old one."
REM     A junction/symlink always reads the current file, so a repo fix
REM     takes effect on the next session with no re-copy step.
REM
REM Why junction and not a plain symlink:
REM     Creating symlinks on Windows needs admin or Developer Mode.
REM     `mklink /J` (junction) works for directories without either.
REM     Junctions only work for directories, which is all we need.

setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0.."

set "SRC=%CD%\skills"
set "DST=%USERPROFILE%\.dsh\skills"
set "MODE=%~1"
if "%MODE%"=="" set "MODE=link"

echo   repo skills : %SRC%
echo   dsh  skills : %DST%
echo.

if not exist "%SRC%" (
    echo [ERROR] skills/ not found in repo root
    exit /b 1
)

REM ---- status only ----
if /i "%MODE%"=="status" goto :status

if not exist "%DST%" mkdir "%DST%"

REM ---- link / copy each skill ----
for /d %%D in ("%SRC%\*") do (
    set "NAME=%%~nxD"
    set "TARGET=%DST%\%%~nxD"

    REM remove stale entry first (a real dir left by an earlier copy,
    REM or an old junction pointing somewhere else)
    if exist "!TARGET!" (
        fsutil reparsepoint query "!TARGET!" >nul 2>&1
        if !errorlevel! equ 0 (
            rmdir "!TARGET!" 2>nul
        ) else (
            rmdir /s /q "!TARGET!" 2>nul
        )
    )

    if /i "%MODE%"=="copy" (
        xcopy /e /i /q /y "%%D" "!TARGET!" >nul
        echo   copied  !NAME!
    ) else (
        mklink /J "!TARGET!" "%%D" >nul 2>&1
        if !errorlevel! equ 0 (
            echo   linked  !NAME!
        ) else (
            echo   [WARN] link failed for !NAME!, falling back to copy
            xcopy /e /i /q /y "%%D" "!TARGET!" >nul
            echo   copied  !NAME!  ^(junction not permitted^)
        )
    )
)

echo.
echo ---- verify ----
call :count
goto :eof

:status
echo ---- current state ----
call :count
goto :eof

:count
set /a N=0
set /a BAD=0
for /d %%D in ("%DST%\*") do (
    set /a N+=1
    if not exist "%%D\SKILL.md" (
        set /a BAD+=1
        echo   [!] %%~nxD has no SKILL.md
    )
)
echo   mounted skills: !N!
if !BAD! gtr 0 (
    echo   broken: !BAD!
) else (
    echo   all have SKILL.md
)
echo.
echo   NOTE: a new DSH session is needed to pick up changes.
echo         Skills are loaded at session start, not per call.
goto :eof
