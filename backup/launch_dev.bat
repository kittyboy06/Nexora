@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

set "MODE="
set "AUTO_YES=0"

:parse_args
if "%~1"=="" goto :after_args
if /i "%~1"=="--help" goto :usage
if /i "%~1"=="-h" goto :usage
if /i "%~1"=="/?" goto :usage
if /i "%~1"=="-y" (
    set "AUTO_YES=1"
    shift
    goto :parse_args
)
if /i "%~1"=="--yes" (
    set "AUTO_YES=1"
    shift
    goto :parse_args
)
if not defined MODE (
    set "MODE=%~1"
    shift
    goto :parse_args
)
shift
goto :parse_args

:after_args
if not defined MODE set "MODE=launch"

set "VALID_MODE=0"
for %%M in (launch test live smoke backend doctor) do (
    if /i "%MODE%"=="%%M" set "VALID_MODE=1"
)
if "%VALID_MODE%"=="0" (
    echo [FAIL] Unknown mode: "%MODE%"
    echo.
    goto :usage_error
)

echo.
echo ======================================================================
echo   NEXORA Dev Launcher - Pre-Flight Dependency Check ^(mode: %MODE%^)
echo ======================================================================
echo.

set "DEP_FAILED=0"
set "PYTHON_EXE="
set "DOTNET_EXE="

:: ----------------------------------------------------------------------
:: 1. PowerShell Check
:: ----------------------------------------------------------------------
where powershell >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [FAIL] PowerShell ^(powershell.exe^) not found in PATH.
    set "DEP_FAILED=1"
) else (
    echo [OK]   PowerShell found.
)

if not exist "%ROOT_DIR%\scripts\dev.ps1" (
    echo [FAIL] Missing launcher script: scripts\dev.ps1
    set "DEP_FAILED=1"
)

:: ----------------------------------------------------------------------
:: 2. Python 3.11+ Runtime Check & Install
:: ----------------------------------------------------------------------
call :find_python
if not defined PYTHON_EXE goto :prompt_install_python

for /f "tokens=2 delims= " %%V in ('""!PYTHON_EXE!" --version 2^>^&1"') do set "PY_VER=%%V"
"!PYTHON_EXE!" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [WARN] Python !PY_VER! found at "!PYTHON_EXE!", but Python 3.11+ is required.
    goto :prompt_install_python
)
echo [OK]   Python !PY_VER! ^("!PYTHON_EXE!"^)
goto :check_python_pkgs

:prompt_install_python
echo [MISS] Python 3.11+ runtime not found.
call :confirm_install "Install Python 3.12 now?"
if errorlevel 1 (
    echo [FAIL] Python 3.11+ is required.
    echo        Install manually: winget install Python.Python.3.12
    set "DEP_FAILED=1"
    goto :after_python_check
)
call :install_python
call :refresh_path
call :find_python
if not defined PYTHON_EXE (
    echo [FAIL] Python installation did not produce a detectable python.exe in this session.
    echo        Try opening a new terminal or installing Python 3.11+ manually.
    set "DEP_FAILED=1"
    goto :after_python_check
)
for /f "tokens=2 delims= " %%V in ('""!PYTHON_EXE!" --version 2^>^&1"') do set "PY_VER=%%V"
"!PYTHON_EXE!" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [FAIL] Python !PY_VER! at "!PYTHON_EXE!" is still below 3.11.
    set "DEP_FAILED=1"
    goto :after_python_check
)
echo [OK]   Python !PY_VER! installed ^("!PYTHON_EXE!"^)

:: ----------------------------------------------------------------------
:: 3. Python Dependencies Check & Install
:: ----------------------------------------------------------------------
:check_python_pkgs
set "CHECK_PKGS=fastapi, uvicorn, pydantic, pydantic_settings, httpx, yaml, psutil"
if /i "%MODE%"=="test" set "CHECK_PKGS=!CHECK_PKGS!, pytest"
if /i "%MODE%"=="live" set "CHECK_PKGS=!CHECK_PKGS!, pytest"

if /i "%MODE%"=="doctor" (
    "!PYTHON_EXE!" -c "import importlib.util; pkgs=[p.strip() for p in '!CHECK_PKGS!'.split(',')]; missing=[p for p in pkgs if importlib.util.find_spec(p) is None]; print('[WARN] Missing Python packages: ' + ', '.join(missing)) if missing else print('[OK]   Python core packages verified.')"
    goto :after_python_check
)

"!PYTHON_EXE!" -c "import importlib.util, sys; pkgs=[p.strip() for p in '!CHECK_PKGS!'.split(',')]; missing=[p for p in pkgs if importlib.util.find_spec(p) is None]; print('[MISS] Missing Python packages: ' + ', '.join(missing)) if missing else print('[OK]   Python core packages verified.'); sys.exit(1 if missing else 0)"
if %ERRORLEVEL% equ 0 goto :after_python_check

call :confirm_install "Install Python dependencies from backend\requirements.txt now?"
if errorlevel 1 (
    echo [FAIL] Missing required Python packages.
    echo        Run: "!PYTHON_EXE!" -m pip install -r backend\requirements.txt
    set "DEP_FAILED=1"
    goto :after_python_check
)

echo [INFO] Installing Python dependencies...
"!PYTHON_EXE!" -m pip --version >nul 2>&1
if %ERRORLEVEL% neq 0 (
    "!PYTHON_EXE!" -m ensurepip --upgrade
)
"!PYTHON_EXE!" -m pip install --prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu -r "%ROOT_DIR%\backend\requirements.txt"
if %ERRORLEVEL% neq 0 (
    echo [WARN] Full requirements install failed ^(often due to llama-cpp-python needing C++ Build Tools^).
    echo [INFO] Installing core Python dependencies without llama-cpp-python...
    set "TMP_REQ=%TEMP%\nexora_req_nolcpp.txt"
    findstr /v /i "llama-cpp-python" "%ROOT_DIR%\backend\requirements.txt" > "!TMP_REQ!"
    "!PYTHON_EXE!" -m pip install --prefer-binary -r "!TMP_REQ!"
    set "CORE_PIP_ERR=!ERRORLEVEL!"
    if exist "!TMP_REQ!" del /q "!TMP_REQ!" >nul 2>&1
    if !CORE_PIP_ERR! neq 0 (
        echo [FAIL] pip install failed.
        set "DEP_FAILED=1"
        goto :after_python_check
    )
    echo [WARN] Core dependencies installed. Local GGUF inference ^(llama-cpp-python^) was skipped.
    echo        To enable local GGUF models later, install VS Build Tools ^(C++^) or run:
    echo        "!PYTHON_EXE!" -m pip install llama-cpp-python --prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
)

"!PYTHON_EXE!" -c "import importlib.util, sys; pkgs=[p.strip() for p in '!CHECK_PKGS!'.split(',')]; missing=[p for p in pkgs if importlib.util.find_spec(p) is None]; print('[FAIL] Still missing Python packages: ' + ', '.join(missing)) if missing else print('[OK]   Python core packages installed and verified.'); sys.exit(1 if missing else 0)"
if %ERRORLEVEL% neq 0 set "DEP_FAILED=1"

:after_python_check

:: ----------------------------------------------------------------------
:: 4. .NET 8 SDK Check & Install (Required for launch mode)
:: ----------------------------------------------------------------------
call :find_dotnet8
if "%DOTNET8_FOUND%"=="1" (
    echo [OK]   .NET 8 SDK ^("!DOTNET_EXE!"^)
    goto :after_dotnet_check
)

if /i not "%MODE%"=="launch" (
    echo [WARN] .NET 8 SDK ^(dotnet.exe^) not found ^(not required for mode "%MODE%"^).
    goto :after_dotnet_check
)

echo [MISS] .NET 8 SDK ^(dotnet.exe^) not found. Required to build/run the WinUI 3 desktop app.
call :confirm_install "Install .NET 8 SDK now?"
if errorlevel 1 (
    echo [FAIL] .NET 8 SDK is required for launch mode.
    echo        Install: winget install Microsoft.DotNet.SDK.8
    echo        Or run backend only: launch_dev.bat backend
    set "DEP_FAILED=1"
    goto :after_dotnet_check
)

call :install_dotnet8
call :refresh_path
call :find_dotnet8
if "%DOTNET8_FOUND%"=="1" (
    echo [OK]   .NET 8 SDK installed ^("!DOTNET_EXE!"^)
) else (
    echo [FAIL] .NET 8 SDK installation completed, but dotnet 8 SDK was not detected.
    echo        Try opening a new terminal or installing from https://dotnet.microsoft.com/download/dotnet/8.0
    set "DEP_FAILED=1"
)

:after_dotnet_check

:: ----------------------------------------------------------------------
:: 5. Project Files & Config Check
:: ----------------------------------------------------------------------
if /i "%MODE%"=="launch" (
    if not exist "%ROOT_DIR%\desktop\Nexora.Desktop\Nexora.Desktop.csproj" (
        echo [FAIL] Missing desktop project: desktop\Nexora.Desktop\Nexora.Desktop.csproj
        set "DEP_FAILED=1"
    )
)

if not exist "%ROOT_DIR%\.env" (
    if exist "%ROOT_DIR%\backend\.env.example" (
        echo [WARN] .env not found. Run scripts\bootstrap.ps1 or copy backend\.env.example to .env.
    )
)

echo.
if "%DEP_FAILED%"=="1" (
    echo ======================================================================
    echo   Dependency check failed. Please resolve the [FAIL] items above.
    echo ======================================================================
    echo.
    exit /b 1
)

echo All required dependencies verified. Starting NEXORA ^(%MODE%^)...
echo.

if /i "%MODE%"=="live" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT_DIR%\scripts\dev.ps1" -Mode test -IncludeLive
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT_DIR%\scripts\dev.ps1" -Mode "%MODE%"
)

exit /b %ERRORLEVEL%

:: ======================================================================
:: Subroutines
:: ======================================================================

:confirm_install
if "%AUTO_YES%"=="1" exit /b 0
set "ANS="
set /p "ANS=       %~1 [Y/n]: "
if not defined ANS exit /b 0
if /i "%ANS%"=="y" exit /b 0
if /i "%ANS%"=="yes" exit /b 0
exit /b 1

:find_python
set "PYTHON_EXE="
if exist "%ROOT_DIR%\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\.venv\Scripts\python.exe"
    goto :eof
)
if exist "%ROOT_DIR%\backend\.venv\Scripts\python.exe" (
    set "PYTHON_EXE=%ROOT_DIR%\backend\.venv\Scripts\python.exe"
    goto :eof
)
for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PYTHON_EXE set "PYTHON_EXE=%%P"
)
if not defined PYTHON_EXE (
    for %%D in ("%LOCALAPPDATA%\Programs\Python\Python314" "%LOCALAPPDATA%\Programs\Python\Python313" "%LOCALAPPDATA%\Programs\Python\Python312" "%LOCALAPPDATA%\Programs\Python\Python311" "C:\Python314" "C:\Python313" "C:\Python312" "C:\Python311") do (
        if not defined PYTHON_EXE if exist "%%~D\python.exe" set "PYTHON_EXE=%%~D\python.exe"
    )
)
goto :eof

:install_python
where winget >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [WARN] winget not found. Cannot auto-install Python.
    echo        Download Python 3.12 from: https://www.python.org/downloads/
    goto :eof
)
echo [INFO] Installing Python 3.12 via winget...
winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
goto :eof

:find_dotnet8
set "DOTNET_EXE="
set "DOTNET8_FOUND=0"
for /f "delims=" %%D in ('where dotnet 2^>nul') do (
    if not defined DOTNET_EXE set "DOTNET_EXE=%%D"
)
if not defined DOTNET_EXE if exist "%LOCALAPPDATA%\Microsoft\dotnet\dotnet.exe" (
    set "DOTNET_EXE=%LOCALAPPDATA%\Microsoft\dotnet\dotnet.exe"
)
if not defined DOTNET_EXE if exist "C:\Program Files\dotnet\dotnet.exe" (
    set "DOTNET_EXE=C:\Program Files\dotnet\dotnet.exe"
)
if not defined DOTNET_EXE goto :eof
for /f "delims=" %%S in ('""!DOTNET_EXE!" --list-sdks 2^>nul ^| findstr /b "8." "') do (
    set "DOTNET8_FOUND=1"
)
goto :eof

:install_dotnet8
where winget >nul 2>&1
if %ERRORLEVEL% equ 0 (
    echo [INFO] Installing .NET 8 SDK via winget...
    winget install --id Microsoft.DotNet.SDK.8 -e --accept-package-agreements --accept-source-agreements
    if !ERRORLEVEL! equ 0 goto :eof
    echo [WARN] winget install exited with code !ERRORLEVEL!. Trying dotnet-install.ps1 fallback...
)
echo [INFO] Installing .NET 8 SDK to %LOCALAPPDATA%\Microsoft\dotnet via dotnet-install.ps1...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s = Join-Path $env:TEMP 'dotnet-install.ps1'; Invoke-WebRequest -Uri 'https://dot.net/v1/dotnet-install.ps1' -OutFile $s; & $s -Channel 8.0 -InstallDir (Join-Path $env:LOCALAPPDATA 'Microsoft\dotnet')"
goto :eof

:refresh_path
for /f "delims=" %%P in ('powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')" 2^>nul') do (
    set "PATH=%%P"
)
goto :eof

:usage
echo Usage: launch_dev.bat [mode] [-y^|--yes]
echo.
echo Modes:
echo   launch   ^(default^) Start FastAPI backend and launch WinUI 3 desktop app
echo   backend  Start only the FastAPI backend in foreground with --reload
echo   smoke    Start temporary backend and verify core REST API endpoints
echo   test     Run the full test suite
echo   live     Run the full test suite including live HF/GGUF tests
echo   doctor   Run pre-flight diagnostics
echo.
echo Options:
echo   -y, --yes  Automatically install missing dependencies without prompting
exit /b 0

:usage_error
echo Usage: launch_dev.bat [launch^|backend^|smoke^|test^|live^|doctor] [-y^|--yes]
exit /b 1
