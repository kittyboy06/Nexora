@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"

echo ============================================
echo   NEXORA - Build Standalone Windows App
echo ============================================
echo.

echo [1/4] Stopping running NEXORA / llama-server processes if any...
taskkill /F /IM NEXORA.exe >nul 2>&1
taskkill /F /IM llama-server.exe >nul 2>&1

echo [2/4] Building frontend UI (ui/dist)...
pushd "%ROOT%ui"
if not exist "node_modules" (
    call npm install
    if errorlevel 1 goto :fail_popd
)
call npm run build
if errorlevel 1 goto :fail_popd
popd

echo [3/5] Packing embedded llama-server runtime...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\pack-llama.ps1"
if errorlevel 1 goto :fail_popd

echo [4/5] Building native desktop binary (nexora-desktop)...
pushd "%ROOT%"
cargo build --release -p nexora-desktop
if errorlevel 1 goto :fail_popd

echo [5/5] Packaging dist-windows\NEXORA.exe...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\build-windows.ps1"
if errorlevel 1 goto :fail_popd
popd

echo.
echo Done! Standalone app ready at:
echo   %ROOT%dist-windows\NEXORA.exe
echo.
pause
exit /b 0

:fail_popd
popd
echo.
echo Build failed! See the errors above.
pause
exit /b 1
