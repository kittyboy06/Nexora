<#
.SYNOPSIS
    Runs the NEXORA Pre-Flight Diagnostics Doctor.

.DESCRIPTION
    Validates Python runtime, .NET 8 SDK, local GGUF runtime & models directory, Windows Job Objects,
    and SQLite WAL storage permissions.

.PARAMETER Json
    Outputs structured JSON instead of human-readable report.

.EXAMPLE
    .\scripts\doctor.ps1
    .\scripts\doctor.ps1 -Json
#>

param(
    [switch]$Json
)

$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "common.ps1")
$repoRoot = Get-NexoraRepoRoot $PSScriptRoot
Set-Location $repoRoot

$pythonExe = Resolve-NexoraPython $repoRoot
$argsList = @("-m", "backend.app.cli.doctor")
if ($Json) {
    $argsList += "--json"
}

& $pythonExe $argsList
exit $LASTEXITCODE
