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

Write-Host "[3/4] Staging runtime files in dist\ and root..." -ForegroundColor Cyan
$DistDir = Join-Path $ProjectRoot "dist"
$BuiltExe = Join-Path $DistDir "Sonivelt.exe"
$RootExe = Join-Path $ProjectRoot "Sonivelt.exe"
if (Test-Path $BuiltExe) {
    Copy-Item $BuiltExe $RootExe -Force
}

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

Write-Host "[4/4] Creating portable release archive dist\Sonivelt-win64.zip..." -ForegroundColor Cyan
$ZipPath = Join-Path $DistDir "Sonivelt-win64.zip"
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}
$ArchiveItems = @($BuiltExe)
if (Test-Path (Join-Path $DistDir "config.json")) {
    $ArchiveItems += (Join-Path $DistDir "config.json")
}
if (Test-Path (Join-Path $DistDir "bin")) {
    $ArchiveItems += (Join-Path $DistDir "bin")
}
Compress-Archive -Path $ArchiveItems -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host "`n[OK] Build complete:" -ForegroundColor Green
Write-Host "     Root EXE : $RootExe" -ForegroundColor Green
Write-Host "     Dist EXE : $BuiltExe" -ForegroundColor Green
Write-Host "     Release  : $ZipPath" -ForegroundColor Green
