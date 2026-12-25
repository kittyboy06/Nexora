@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"

:: Configure Rust toolchain on D:\Rust if present, otherwise fallback to default user profile
if exist "D:\Rust\.cargo\bin\cargo.exe" (
    set "RUSTUP_HOME=D:\Rust\.rustup"
    set "CARGO_HOME=D:\Rust\.cargo"
    set "PATH=D:\Rust\.cargo\bin;%PATH%"
) else if exist "%USERPROFILE%\.cargo\bin\cargo.exe" (
    set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
)

where cargo >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Rust/Cargo not found. Install Rust from https://rustup.rs/ and try again.
    pause
    exit /b 1
)

where npm >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Node.js/npm not found. Install Node.js 20+ and try again.
    pause
    exit /b 1
)

if not exist "ui\node_modules" (
    echo [NEXORA] Installing frontend dependencies...
    call npm --prefix ui ci
    if errorlevel 1 (
        echo [ERROR] Failed to install frontend dependencies.
        pause
        exit /b 1
    )
)

cargo tauri --version >nul 2>&1
if errorlevel 1 (
    echo [NEXORA] Installing Tauri CLI ^(first-time setup^)...
    cargo install tauri-cli --locked
    if errorlevel 1 (
        echo [ERROR] Failed to install tauri-cli.
        pause
        exit /b 1
    )
)

if /i "%~1"=="--build" (
    echo [NEXORA] Building release installer...
    cargo tauri build
) else (
    echo [NEXORA] Launching NEXORA desktop app...
    cargo tauri dev
)

if errorlevel 1 (
    echo [ERROR] NEXORA exited with an error.
    pause
    exit /b 1
)
