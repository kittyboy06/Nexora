<#
.SYNOPSIS
    Shared helper functions for NEXORA PowerShell automation scripts.
#>

function Get-NexoraRepoRoot {
    param([string]$ScriptRoot = $PSScriptRoot)
    return (Split-Path -Parent $ScriptRoot)
}

function Resolve-NexoraPython {
    param([string]$RepoRoot = (Get-NexoraRepoRoot))
    $candidates = @(
        (Join-Path $RepoRoot ".venv\Scripts\python.exe"),
        (Join-Path $RepoRoot "backend\.venv\Scripts\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    $cmd = Get-Command "python" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw "Python runtime not found in .venv, backend\.venv, or PATH."
}

function Resolve-NexoraDotnet {
    $cmd = Get-Command "dotnet" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        "$env:LOCALAPPDATA\Microsoft\dotnet\dotnet.exe",
        "C:\Program Files\dotnet\dotnet.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    throw ".NET 8 SDK (dotnet.exe) not found."
}
