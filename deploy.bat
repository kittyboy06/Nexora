@echo off
setlocal enabledelayedexpansion

title NEXORA Desktop Control Plane - Build and Deploy

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
cd /d "%ROOT_DIR%"

set "PS_ARGS="

:parse_args
if "%~1"=="" goto after_args
if /i "%~1"=="run" set "PS_ARGS=!PS_ARGS! -Run" & goto next_arg
if /i "%~1"=="--run" set "PS_ARGS=!PS_ARGS! -Run" & goto next_arg
if /i "%~1"=="-r" set "PS_ARGS=!PS_ARGS! -Run" & goto next_arg
if /i "%~1"=="--skip-backend" set "PS_ARGS=!PS_ARGS! -SkipBackendFreeze" & goto next_arg
if /i "%~1"=="--skip-freeze" set "PS_ARGS=!PS_ARGS! -SkipBackendFreeze" & goto next_arg
if /i "%~1"=="--framework-dependent" set "PS_ARGS=!PS_ARGS! -FrameworkDependent" & goto next_arg
if /i "%~1"=="--clean" set "PS_ARGS=!PS_ARGS! -Clean" & goto next_arg
:next_arg
shift
goto parse_args
:after_args

powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT_DIR%\scripts\package-standalone.ps1"%PS_ARGS%
if %ERRORLEVEL% neq 0 (
    echo [ERROR] Build failed with exit code %ERRORLEVEL%.
    exit /b %ERRORLEVEL%
)

echo Done.
