$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Root "dist-windows"

New-Item -ItemType Directory -Force -Path $Dist, (Join-Path $Dist "ui"), (Join-Path $Dist "bin"), (Join-Path $Dist "models"), (Join-Path $Dist "data") | Out-Null

Copy-Item -Path (Join-Path $Root "target\release\nexora-server.exe") -Destination (Join-Path $Dist "nexora-server.exe") -Force
Copy-Item -Path (Join-Path $Root "ui\dist\*") -Destination (Join-Path $Dist "ui") -Recurse -Force

if (Test-Path (Join-Path $Root "bin\cpu")) {
    Copy-Item -Path (Join-Path $Root "bin\cpu") -Destination (Join-Path $Dist "bin\cpu") -Recurse -Force
}
if (Test-Path (Join-Path $Root "bin\cuda")) {
    Copy-Item -Path (Join-Path $Root "bin\cuda") -Destination (Join-Path $Dist "bin\cuda") -Recurse -Force
}

Write-Host "Standalone Windows build assembled at: $Dist"
