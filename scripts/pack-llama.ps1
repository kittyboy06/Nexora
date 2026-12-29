param(
    [string]$SourceDir = "",
    [string]$OutZip = "$PSScriptRoot\..\crates\nexora-llm\embedded\llama-runtime.zip"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

if ([string]::IsNullOrWhiteSpace($SourceDir)) {
    $TauriBin = Join-Path $Root "src-tauri\binaries"
    $CpuBin = Join-Path $Root "bin\cpu"
    if (Test-Path (Join-Path $TauriBin "llama-server-x86_64-pc-windows-msvc.exe")) {
        $SourceDir = $TauriBin
    } elseif (Test-Path (Join-Path $CpuBin "llama-server.exe")) {
        $SourceDir = $CpuBin
    } else {
        throw "No llama-server binaries found in src-tauri\binaries or bin\cpu."
    }
}

$OutDir = Split-Path -Parent $OutZip
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

# Stage only llama-server and its runtime DLLs (exclude unrelated CLI tools)
$StageDir = Join-Path $env:TEMP ("nexora-llama-stage-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null

try {
    Get-ChildItem -Path $SourceDir -File | ForEach-Object {
        $name = $_.Name
        if ($name -eq "llama-server-x86_64-pc-windows-msvc.exe" -or $name -eq "llama-server.exe") {
            Copy-Item -Path $_.FullName -Destination (Join-Path $StageDir "llama-server.exe") -Force
        } elseif ($name -eq "llama-server") {
            Copy-Item -Path $_.FullName -Destination (Join-Path $StageDir "llama-server") -Force
        } elseif ($name -like "*.dll" -or $name -like "*.so*" -or $name -like "*.dylib") {
            Copy-Item -Path $_.FullName -Destination (Join-Path $StageDir $name) -Force
        }
    }

    if (-not (Test-Path (Join-Path $StageDir "llama-server.exe")) -and -not (Test-Path (Join-Path $StageDir "llama-server"))) {
        throw "Staged runtime is missing llama-server executable."
    }

    if (Test-Path $OutZip) {
        Remove-Item -Path $OutZip -Force
    }

    Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $OutZip -CompressionLevel Optimal
    $SizeMB = [math]::Round((Get-Item $OutZip).Length / 1MB, 2)
    Write-Host "Packed embedded llama-server runtime: $OutZip ($SizeMB MB)"
} finally {
    Remove-Item -Path $StageDir -Recurse -Force -ErrorAction SilentlyContinue
}
