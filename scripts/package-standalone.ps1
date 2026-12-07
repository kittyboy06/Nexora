# NEXORA Standalone Executable Packaging Automation Script
# Builds both Python backend engine (via nexora-server.spec) and WinUI 3 desktop into a single self-contained Nexora.exe

[CmdletBinding()]
param(
    [switch]$SkipBackendFreeze,
    [switch]$FrameworkDependent,
    [switch]$Clean,
    [switch]$Run,
    [string]$Configuration = "Release"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

$repoRoot = Get-NexoraRepoRoot $PSScriptRoot
Set-Location $repoRoot

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "       NEXORA - Standalone Executable Packaging Build       " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Terminate running instances to prevent file write locks
foreach ($procName in @("Nexora", "Nexora.Desktop", "nexora-server")) {
    Get-Process -Name $procName -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# 1. Resolve toolchains
$pythonCmd = Resolve-NexoraPython $repoRoot
$dotnetCmd = Resolve-NexoraDotnet
Write-Host "[1/4] Checking prerequisites..." -ForegroundColor Yellow
Write-Host "  Python   : $pythonCmd"
Write-Host "  .NET CLI : $dotnetCmd"

$resourcesDir = Join-Path $repoRoot "desktop\Nexora.Desktop\Resources"
$distServerDir = Join-Path $repoRoot "dist\server"
$distStandalone = Join-Path $repoRoot "dist\standalone"
$buildServerDir = Join-Path $repoRoot "build\server"
$specPath = Join-Path $repoRoot "nexora-server.spec"

if ($Clean) {
    foreach ($dir in @($distServerDir, $distStandalone, $buildServerDir)) {
        if (Test-Path $dir) { Remove-Item -Path $dir -Recurse -Force }
    }
}
New-Item -ItemType Directory -Force -Path $resourcesDir, $distServerDir, $distStandalone, $buildServerDir | Out-Null

$serverExe = Join-Path $resourcesDir "nexora-server.exe"

# 2. Frozen Backend Server Build using authoritative nexora-server.spec
if (-not $SkipBackendFreeze) {
    Write-Host "[2/4] Freezing Python backend via nexora-server.spec..." -ForegroundColor Yellow
    & $pythonCmd -m PyInstaller --noconfirm --clean `
        --distpath $distServerDir `
        --workpath $buildServerDir `
        $specPath

    if ($LASTEXITCODE -ne 0) {
        Write-Error "Backend PyInstaller build failed."
    }

    Copy-Item (Join-Path $distServerDir "nexora-server.exe") $serverExe -Force
    Write-Host "  Frozen backend built: $serverExe ($([math]::Round((Get-Item $serverExe).Length / 1MB, 2)) MB)" -ForegroundColor Green
} else {
    Write-Host "[2/4] Skipping backend freeze (using existing $serverExe)..." -ForegroundColor Yellow
}

if (-not (Test-Path $serverExe)) {
    Write-Error "Backend server executable not found at $serverExe. Aborting build."
}

# 3. Publish Single-File Standalone Executable
Write-Host "[3/4] Publishing standalone WinUI 3 Desktop single-file binary..." -ForegroundColor Yellow
$desktopProj = Join-Path $repoRoot "desktop\Nexora.Desktop\Nexora.Desktop.csproj"
$selfContained = if ($FrameworkDependent) { "false" } else { "true" }

& $dotnetCmd publish $desktopProj `
    -c $Configuration `
    -p:Platform=x64 `
    -r win-x64 `
    -p:PublishSingleFile=true `
    -p:SelfContained=$selfContained `
    -p:IncludeNativeLibrariesForSelfExtract=true `
    -o $distStandalone

if ($LASTEXITCODE -ne 0) {
    Write-Error "Desktop publish failed."
}

$finalExe = Join-Path $distStandalone "Nexora.exe"
if (-not (Test-Path $finalExe)) {
    $desktopExe = Join-Path $distStandalone "Nexora.Desktop.exe"
    if (Test-Path $desktopExe) {
        Copy-Item $desktopExe $finalExe -Force
    }
}

# 4. Final Validation & Output Summary
Write-Host "[4/4] Finalizing and computing binary verification..." -ForegroundColor Yellow
if (Test-Path $finalExe) {
    $item = Get-Item $finalExe
    $hash = (Get-FileHash $finalExe -Algorithm SHA256).Hash
    $sizeMb = [math]::Round($item.Length / 1MB, 2)

    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host "  BUILD SUCCESSFUL - STANDALONE EXECUTABLE READY" -ForegroundColor Green
    Write-Host "  Output Binary : $($item.FullName)" -ForegroundColor White
    Write-Host "  File Size     : $sizeMb MB" -ForegroundColor White
    Write-Host "  SHA256 Hash   : $hash" -ForegroundColor White
    Write-Host "============================================================" -ForegroundColor Green

    if ($Run) {
        Start-Process -FilePath $finalExe
    }
} else {
    Write-Error "Failed to produce final executable at $finalExe"
}
