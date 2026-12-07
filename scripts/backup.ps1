<#
.SYNOPSIS
    Creates an atomic, consistent backup archive of NEXORA state and data.

.DESCRIPTION
    1. Flushes and truncates SQLite Write-Ahead Logs (WAL) for all NEXORA databases.
    2. Packages state directories and model settings into a ZIP archive.
    3. Excludes ephemeral logs, models weights, and quarantine folders.
    4. Computes and generates a SHA-256 checksum file alongside the archive.

.PARAMETER BackupPath
    Custom destination path for the backup ZIP. If omitted, saves to backups/nexora-backup-TIMESTAMP.zip.

.EXAMPLE
    .\scripts\backup.ps1
    .\scripts\backup.ps1 -BackupPath "D:\Backups\nexora-pre-upgrade.zip"
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$BackupPath
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")
$ProjectRoot = Get-NexoraRepoRoot $PSScriptRoot
Set-Location -Path $ProjectRoot
$PythonExe = Resolve-NexoraPython $ProjectRoot

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "               NEXORA Atomic Backup Utility               " -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""

$DataDir = Join-Path $ProjectRoot "data"
$BackupsDir = Join-Path $ProjectRoot "backups"
if (-not (Test-Path $BackupsDir)) {
    New-Item -ItemType Directory -Path $BackupsDir -Force | Out-Null
}

$Timestamp = (Get-Date).ToUniversalTime().ToString("yyyyMMdd_HHmmss_fff")
if (-not $BackupPath) {
    $BackupPath = Join-Path $BackupsDir "nexora-backup-$Timestamp.zip"
} else {
    $BackupDir = Split-Path -Parent $BackupPath
    if ($BackupDir -and -not (Test-Path $BackupDir)) {
        New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
    }
}

$ChecksumPath = "$BackupPath.sha256"

Write-Host "[1/4] Checkpointing SQLite WAL logs (atomic truncate)..." -ForegroundColor Yellow
$checkpointScript = @"
import sqlite3
from pathlib import Path

db_targets = [
    Path('data/memory/nexora_memory.db'),
    Path('data/scheduler/nexora_scheduler.db'),
    Path('data/rag/nexora_rag.db'),
    Path('data/cache/nexora_cache.db'),
    Path('data/tools/execution_history.db'),
]

for db in db_targets:
    if db.exists():
        conn = sqlite3.connect(str(db))
        try:
            conn.execute('PRAGMA wal_checkpoint(TRUNCATE);')
            print(f'Checkpointed: {db}')
        finally:
            conn.close()
"@

try {
    & $PythonExe -c $checkpointScript
    Write-Host "      [OK] SQLite WAL logs truncated successfully." -ForegroundColor Green
} catch {
    Write-Host "      [WARN] SQLite checkpoint threw warning: $_" -ForegroundColor DarkYellow
}

Write-Host ""
Write-Host "[2/4] Assembling state data into archive..." -ForegroundColor Yellow
$stagingDir = Join-Path $env:TEMP "nexora_backup_staging_$Timestamp"
if (Test-Path $stagingDir) { Remove-Item -Path $stagingDir -Recurse -Force }
New-Item -ItemType Directory -Path $stagingDir -Force | Out-Null

$itemsToInclude = @(
    "memory",
    "scheduler",
    "rag",
    "cache",
    "conversations",
    "tasks",
    "skills",
    "mcp",
    "research",
    "sandbox",
    "tools",
    "workspace",
    "model_profiles.json",
    "local_model_settings.json",
    "airllm_models.json"
)

try {
    $copiedCount = 0
    foreach ($item in $itemsToInclude) {
        $srcPath = Join-Path $DataDir $item
        if (Test-Path $srcPath) {
            $destPath = Join-Path $stagingDir $item
            if ((Get-Item $srcPath).PSIsContainer) {
                Copy-Item -Path $srcPath -Destination $destPath -Recurse -Force
            } else {
                Copy-Item -Path $srcPath -Destination $destPath -Force
            }
            $copiedCount++
        }
    }

    $manifest = @{
        backup_timestamp_utc = (Get-Date).ToUniversalTime().ToString("o")
        version = "1.2.0"
        machine = $env:COMPUTERNAME
        user = $env:USERNAME
        items_backed_up = $copiedCount
    } | ConvertTo-Json -Depth 3

    Set-Content -Path (Join-Path $stagingDir "backup_manifest.json") -Value $manifest -Encoding utf8

    Write-Host "[3/4] Compressing to $BackupPath..." -ForegroundColor Yellow
    if (Test-Path $BackupPath) {
        Remove-Item -Path $BackupPath -Force
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory($stagingDir, $BackupPath)
} finally {
    if (Test-Path $stagingDir) { Remove-Item -Path $stagingDir -Recurse -Force -ErrorAction SilentlyContinue }
}

$zipFileInfo = Get-Item $BackupPath
$sizeKb = [math]::Round($zipFileInfo.Length / 1024, 2)
Write-Host "      [OK] Archive created ($sizeKb KB)." -ForegroundColor Green
Write-Host ""

Write-Host "[4/4] Computing SHA-256 checksum..." -ForegroundColor Yellow
$hashResult = Get-FileHash -Path $BackupPath -Algorithm SHA256
$hashString = "$($hashResult.Hash)  $([System.IO.Path]::GetFileName($BackupPath))"
Set-Content -Path $ChecksumPath -Value $hashString -Encoding utf8

Write-Host "      [OK] SHA-256: $($hashResult.Hash)" -ForegroundColor Green
Write-Host "      [OK] Saved checksum file to: $ChecksumPath" -ForegroundColor Green
Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "   BACKUP COMPLETED SUCCESSFULLY                          " -ForegroundColor Green
Write-Host "   Destination: $BackupPath                               " -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Cyan
