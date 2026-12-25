param(
    [string]$Tag = "b13710",
    [ValidateSet("both", "cpu", "cuda")]
    [string]$Mode = "both",
    [string]$OutRoot = "$PSScriptRoot\..\bin"
)

$ErrorActionPreference = "Stop"

function Install-LlamaVariant([string]$Variant, [string]$SubDir) {
    $Dest = Join-Path $OutRoot $SubDir
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    $AssetName = "llama-$Tag-bin-$Variant.zip"
    $Url = "https://github.com/ggml-org/llama.cpp/releases/download/$Tag/$AssetName"
    $ZipPath = Join-Path $env:TEMP $AssetName

    Write-Host "Downloading $Url ..."
    Invoke-WebRequest -Uri $Url -OutFile $ZipPath -UseBasicParsing
    Write-Host "Extracting to $Dest ..."
    Expand-Archive -Path $ZipPath -DestinationPath $Dest -Force
    Remove-Item -Path $ZipPath -Force -ErrorAction SilentlyContinue

    $Exe = Join-Path $Dest "llama-server.exe"
    if (-not (Test-Path $Exe)) {
        throw "llama-server.exe not found in $Dest"
    }
    Write-Host "Installed $Exe"
}

if ($Mode -eq "both" -or $Mode -eq "cpu") {
    Install-LlamaVariant "win-cpu-x64" "cpu"
}
if ($Mode -eq "both" -or $Mode -eq "cuda") {
    Install-LlamaVariant "win-cuda-12.4-x64" "cuda"
}
