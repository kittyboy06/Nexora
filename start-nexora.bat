@echo off
setlocal

cd /d "%~dp0"

if "%NEXORA_API_TOKEN%"=="" set "NEXORA_API_TOKEN=dev-token"
if "%NEXORA_BIND%"=="" set "NEXORA_BIND=127.0.0.1:8420"

echo Starting NEXORA 2.0 Backend (%NEXORA_BIND%)...
start "NEXORA Backend" cmd /k "cd /d "%~dp0" && set NEXORA_API_TOKEN=%NEXORA_API_TOKEN% && set NEXORA_BIND=%NEXORA_BIND% && cargo run -p nexora-server"

echo Starting NEXORA 2.0 Frontend (http://localhost:5173)...
start "NEXORA UI" cmd /k "cd /d "%~dp0ui" && npm run dev"

timeout /t 3 /nobreak >nul
start "" "http://localhost:5173"

echo.
echo NEXORA 2.0 is launching!
echo - Backend: http://%NEXORA_BIND%  (Token: %NEXORA_API_TOKEN%)
echo - UI:      http://localhost:5173
endlocal
