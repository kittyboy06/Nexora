$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Root "dist-windows"

New-Item -ItemType Directory -Force -Path $Dist | Out-Null
Stop-Process -Name "NEXORA","llama-server" -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300
Remove-Item -Path (Join-Path $Dist "ui"), (Join-Path $Dist "Run-Nexora.bat"), (Join-Path $Dist "nexora.exe") -Recurse -Force -ErrorAction SilentlyContinue

Copy-Item -Path (Join-Path $Root "target\release\nexora-desktop.exe") -Destination (Join-Path $Dist "NEXORA.exe") -Force
Write-Host "Built native Windows application: $(Join-Path $Dist 'NEXORA.exe')"
