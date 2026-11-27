@echo off
setlocal
cd /d "%~dp0"

set "MODE=%~1"
if "%MODE%"=="" set "MODE=launch"

if /i "%MODE%"=="live" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev.ps1" -Mode test -IncludeLive
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev.ps1" -Mode "%MODE%"
)

exit /b %ERRORLEVEL%
