<#
.SYNOPSIS
    Build script for generating dist\Sonivelt.exe via PyInstaller.
#>

[CmdletBinding()]
param(
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = "python"
}

Write-Host "[1/3] Generating icon if missing..." -ForegroundColor Cyan
if (-not (Test-Path (Join-Path $ProjectRoot "assets\sonivelt.ico"))) {
    New-Item -ItemType Directory -Path (Join-Path $ProjectRoot "assets") -Force | Out-Null
    & $PythonExe -c "from sonivelt.tray.icons import get_status_icon, ReceiverState; get_status_icon(ReceiverState.WAITING, size=256).save('assets/sonivelt.ico', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
}

Write-Host "[2/3] Building Sonivelt.exe with PyInstaller..." -ForegroundColor Cyan
$pyiArgs = @("-m", "PyInstaller", "--noconfirm")
if ($Clean) { $pyiArgs += "--clean" }
$pyiArgs += "sonivelt.spec"
& $PythonExe @pyiArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

Write-Host "[3/3] Staging runtime files in dist\..." -ForegroundColor Cyan
$DistDir = Join-Path $ProjectRoot "dist"
if (-not (Test-Path (Join-Path $DistDir "config.json")) -and (Test-Path (Join-Path $ProjectRoot "config.json"))) {
    Copy-Item (Join-Path $ProjectRoot "config.json") (Join-Path $DistDir "config.json")
}

$SrcBin = Join-Path $ProjectRoot "bin\uxplay\uxplay.exe"
$DstBinDir = Join-Path $DistDir "bin\uxplay"
if ((Test-Path $SrcBin) -and -not (Test-Path (Join-Path $DstBinDir "uxplay.exe"))) {
    Write-Host "  Copying bin\uxplay to dist\bin\uxplay..." -ForegroundColor Gray
    New-Item -ItemType Directory -Path (Join-Path $DistDir "bin") -Force | Out-Null
    Copy-Item (Join-Path $ProjectRoot "bin\uxplay") $DstBinDir -Recurse -Force
}

Write-Host "`n[OK] Build complete: $(Join-Path $DistDir 'Sonivelt.exe')" -ForegroundColor Green
