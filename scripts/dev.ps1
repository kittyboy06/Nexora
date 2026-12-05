<#
.SYNOPSIS
    One-command development launcher and quick-test runner for NEXORA.

.DESCRIPTION
    Makes launching and testing NEXORA fast during development without needing
    to rebuild the full standalone executable:
      - launch (default): Starts the FastAPI backend with --reload (if not already running),
        waits for /api/health, launches the WinUI 3 desktop app, and cleans up on exit.
      - test: Runs the full test suite (scripts/run-all-tests.ps1). Add -IncludeLive for HF/GGUF live tests.
      - smoke: Starts a temporary backend (if needed), verifies key REST endpoints
        (/api/health, /api/models/status, /api/models, /api/models/profiles, /api/conversations),
        prints a summary, and cleans up.
      - backend: Runs only the FastAPI backend in foreground with --reload.
      - doctor: Runs pre-flight diagnostics (python -m backend.app.cli.doctor).

.EXAMPLE
    .\scripts\dev.ps1
    .\scripts\dev.ps1 -Mode test
    .\scripts\dev.ps1 -Mode smoke
    .\scripts\dev.ps1 -Mode doctor
#>

[CmdletBinding()]
param(
    [ValidateSet("launch", "test", "smoke", "backend", "doctor")]
    [string]$Mode = "launch",
    [switch]$IncludeLive,
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -Path $RepoRoot

function Resolve-PythonExe {
    $venvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) { return $venvPy }
    $backendVenvPy = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
    if (Test-Path $backendVenvPy) { return $backendVenvPy }
    return "python"
}

function Resolve-DotnetExe {
    if (Get-Command "dotnet" -ErrorAction SilentlyContinue) { return "dotnet" }
    $candidates = @(
        "$env:LOCALAPPDATA\Microsoft\dotnet\dotnet.exe",
        "C:\Program Files\dotnet\dotnet.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    throw ".NET SDK (dotnet.exe) not found."
}

function Test-BackendHealth {
    param([string]$BaseUrl)
    try {
        $resp = Invoke-RestMethod -Uri "$BaseUrl/api/health" -TimeoutSec 2 -ErrorAction Stop
        return ($resp.status -eq "ok")
    } catch {
        return $false
    }
}

function Start-DevBackendProcess {
    param([string]$PythonExe, [int]$ListenPort)
    $env:PYTHONPATH = $RepoRoot
    $proc = Start-Process -FilePath $PythonExe `
        -ArgumentList @("-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$ListenPort", "--reload", "--no-use-colors", "--no-access-log", "--log-level", "warning") `
        -WorkingDirectory $RepoRoot `
        -PassThru `
        -WindowStyle Minimized
    return $proc
}

function Wait-ForBackend {
    param([string]$BaseUrl, [int]$TimeoutSeconds = 20)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-BackendHealth -BaseUrl $BaseUrl) {
            return $true
        }
        Start-Sleep -Milliseconds 300
    }
    return $false
}

$PythonExe = Resolve-PythonExe
$BaseUrl = "http://127.0.0.1:$Port"

switch ($Mode) {
    "doctor" {
        & $PythonExe -m backend.app.cli.doctor
        exit $LASTEXITCODE
    }

    "test" {
        $runner = Join-Path $PSScriptRoot "run-all-tests.ps1"
        if ($IncludeLive) {
            & $runner -IncludeLive
        } else {
            & $runner
        }
        exit $LASTEXITCODE
    }

    "backend" {
        Write-Host "Starting NEXORA Backend at $BaseUrl (Docs: $BaseUrl/docs)..." -ForegroundColor Cyan
        $env:PYTHONPATH = $RepoRoot
        & $PythonExe -m uvicorn backend.app.main:app --host 127.0.0.1 --port $Port --reload --no-use-colors --no-access-log --log-level warning
        exit $LASTEXITCODE
    }

    "smoke" {
        $startedProc = $null
        $env:PYTHONPATH = $RepoRoot
        if (-not (Test-BackendHealth -BaseUrl $BaseUrl)) {
            Write-Host "[1/2] Starting temporary backend on $BaseUrl..." -ForegroundColor Yellow
            $startedProc = Start-DevBackendProcess -PythonExe $PythonExe -ListenPort $Port
            if (-not (Wait-ForBackend -BaseUrl $BaseUrl -TimeoutSeconds 20)) {
                if ($startedProc -and -not $startedProc.HasExited) { Stop-Process -Id $startedProc.Id -Force }
                throw "Backend failed to become healthy within 20s."
            }
        } else {
            Write-Host "[1/2] Using already-running backend at $BaseUrl." -ForegroundColor Green
        }

        Write-Host "[2/2] Probing core API endpoints..." -ForegroundColor Yellow
        $endpoints = @(
            "/api/health",
            "/api/models/status",
            "/api/models",
            "/api/models/profiles",
            "/api/conversations"
        )
        $failed = 0
        try {
            foreach ($ep in $endpoints) {
                try {
                    $res = Invoke-RestMethod -Uri "$BaseUrl$ep" -TimeoutSec 5 -ErrorAction Stop
                    Write-Host ("  [PASS] {0}" -f $ep) -ForegroundColor Green
                } catch {
                    Write-Host ("  [FAIL] {0} -> {1}" -f $ep, $_.Exception.Message) -ForegroundColor Red
                    $failed++
                }
            }

            $modelStatus = Invoke-RestMethod -Uri "$BaseUrl/api/models/status" -TimeoutSec 5
            Write-Host ""
            Write-Host "  Models Dir   : $($modelStatus.models_dir)" -ForegroundColor Cyan
            Write-Host "  Engine Ready : $($modelStatus.ready) (Backend: $($modelStatus.accel_backend))" -ForegroundColor Cyan
            Write-Host "  Active Model : $(if ($modelStatus.active_model) { $modelStatus.active_model } else { '<none installed>' })" -ForegroundColor Cyan
        } finally {
            if ($startedProc -and -not $startedProc.HasExited) {
                Stop-Process -Id $startedProc.Id -Force -ErrorAction SilentlyContinue
            }
        }
        if ($failed -gt 0) { exit 1 }
        exit 0
    }

    "launch" {
        $DotnetExe = Resolve-DotnetExe
        $startedProc = $null
        $env:PYTHONPATH = $RepoRoot

        if (-not (Test-BackendHealth -BaseUrl $BaseUrl)) {
            Write-Host "[1/3] Starting NEXORA FastAPI backend (--reload) at $BaseUrl..." -ForegroundColor Yellow
            $startedProc = Start-DevBackendProcess -PythonExe $PythonExe -ListenPort $Port
            if (-not (Wait-ForBackend -BaseUrl $BaseUrl -TimeoutSeconds 20)) {
                if ($startedProc -and -not $startedProc.HasExited) { Stop-Process -Id $startedProc.Id -Force }
                throw "Backend did not respond at $BaseUrl/api/health within 20 seconds."
            }
        } else {
            Write-Host "[1/3] Reusing running NEXORA backend at $BaseUrl." -ForegroundColor Green
        }

        Write-Host "[2/3] Backend ready. Swagger UI: $BaseUrl/docs" -ForegroundColor Cyan
        Write-Host "[3/3] Building and launching WinUI 3 Desktop App..." -ForegroundColor Yellow
        try {
            $csproj = Join-Path $RepoRoot "desktop\Nexora.Desktop\Nexora.Desktop.csproj"
            & $DotnetExe build $csproj -c Debug -p:Platform=x64
            if ($LASTEXITCODE -ne 0) {
                throw "Nexora.Desktop build failed with exit code $LASTEXITCODE."
            }
            $exePath = Join-Path $RepoRoot "desktop\Nexora.Desktop\bin\x64\Debug\net8.0-windows10.0.19041.0\Nexora.exe"
            if (-not (Test-Path $exePath)) {
                throw "Built executable not found at $exePath"
            }
            $dotnetCmd = Get-Command $DotnetExe -ErrorAction SilentlyContinue
            if ($dotnetCmd -and -not $env:DOTNET_ROOT) {
                $env:DOTNET_ROOT = Split-Path -Parent $dotnetCmd.Source
            }
            & $exePath
        } finally {
            if ($startedProc -and -not $startedProc.HasExited) {
                Write-Host "Stopping dev backend (PID $($startedProc.Id))..." -ForegroundColor DarkGray
                Stop-Process -Id $startedProc.Id -Force -ErrorAction SilentlyContinue
            }
        }
    }
}
