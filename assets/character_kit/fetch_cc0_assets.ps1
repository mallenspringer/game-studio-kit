# Reproducible fetch & extract script for verified CC0 Character Kit assets.
# Usage: powershell -ExecutionPolicy Bypass -File fetch_cc0_assets.ps1

$ErrorActionPreference = "Stop"
$kitRoot = $PSScriptRoot

# 1. Quaternius Universal Animation Library (Godot Standard, CC0 1.0)
$ualDir = Join-Path $kitRoot "mocap\quaternius_ual"
New-Item -ItemType Directory -Force -Path $ualDir | Out-Null
$ualBase = "https://raw.githubusercontent.com/J-Ponzo/gltf-universal-animation-library/main"
foreach ($pair in @(
    @{ Url = "$ualBase/glTF/AnimationLibrary_Godot_Standard.gltf"; Out = "AnimationLibrary_Godot_Standard.gltf" },
    @{ Url = "$ualBase/glTF/AnimationLibrary_Godot_Standard.bin";  Out = "AnimationLibrary_Godot_Standard.bin" },
    @{ Url = "$ualBase/LICENSE";                                    Out = "LICENSE" }
)) {
    $dst = Join-Path $ualDir $pair.Out
    if (-not (Test-Path $dst)) {
        Write-Host "Downloading $($pair.Out)..."
        Invoke-WebRequest -Uri $pair.Url -OutFile $dst -UseBasicParsing -TimeoutSec 60
    }
}

# 2. Official MakeHuman CC0 System Assets (clothes, gloves, shoes, hair, eyes, teeth)
$mhDir = Join-Path $kitRoot "mpfb_cc0_assets"
$mhZip = Join-Path $mhDir "makehuman_system_assets_cc0.zip"
$mhExt = Join-Path $mhDir "extracted"
New-Item -ItemType Directory -Force -Path $mhDir | Out-Null
if (-not (Test-Path $mhZip)) {
    Write-Host "Downloading makehuman_system_assets_cc0.zip (~268 MB)..."
    curl.exe -L --fail --max-time 300 -o $mhZip "https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip"
    if ($LASTEXITCODE -ne 0) { throw "Failed to download MakeHuman CC0 system assets (exit $LASTEXITCODE)" }
}
if (-not (Test-Path $mhExt)) {
    Write-Host "Extracting makehuman_system_assets_cc0.zip..."
    Expand-Archive -Path $mhZip -DestinationPath $mhExt -Force
}

Write-Host "CC0 character kit assets ready in $kitRoot"
