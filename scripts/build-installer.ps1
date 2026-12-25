<#
.SYNOPSIS
    Reproducible Windows build & optional code-signing pipeline for AetherDeck.
.DESCRIPTION
    1. Verifies .venv and PyInstaller availability.
    2. Runs pytest smoke tests for the tray launcher and startup options.
    3. Generates the application tray icon via Pillow.
    4. Builds the PyInstaller onedir bundle from installer\jarvis-parallax.spec.
    5. Optionally compiles AetherDeckSetup.exe with Inno Setup (ISCC.exe).
    6. Optionally Authenticode-signs built binaries when a cert thumbprint is provided.
#>
[CmdletBinding()]
param(
    [switch]$WithInstaller,
    [switch]$SkipInno,
    [string]$HarnessRoot = $env:AETHERDECK_HARNESS_ROOT,
    [string]$SignCertThumbprint = $(if ($env:AETHERDECK_SIGN_CERT) { $env:AETHERDECK_SIGN_CERT } else { $env:PARALLAX_SIGN_CERT }),
    [string]$TimestampUrl = 'http://timestamp.digicert.com',
    [string]$Version = '1.0.0'
)

$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$specFile = Join-Path $projectRoot 'installer\jarvis-parallax.spec'
$issFile = Join-Path $projectRoot 'installer\jarvis-parallax.iss'
$distExe = Join-Path $projectRoot 'dist\AetherDeck.exe'
$setupExe = Join-Path $projectRoot 'dist\installer\AetherDeckSetup.exe'

function Resolve-SignTool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $kitsRoot = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    if (Test-Path -LiteralPath $kitsRoot) {
        $found = Get-ChildItem -Path $kitsRoot -Filter 'signtool.exe' -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -like '*\x64\signtool.exe' } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

function Resolve-Iscc {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return $candidate
        }
    }
    return $null
}

function Invoke-CodeSign {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [Parameter(Mandatory = $true)][string]$Thumbprint,
        [Parameter(Mandatory = $true)][string]$TimestampServer
    )
    $signTool = Resolve-SignTool
    if (-not $signTool) {
        throw 'signtool.exe was not found. Install the Windows 10/11 SDK or add signtool.exe to PATH.'
    }
    Write-Host "Signing $FilePath ..." -ForegroundColor Cyan
    & $signTool sign /fd SHA256 /sha1 $Thumbprint /tr $TimestampServer /td SHA256 $FilePath
    if ($LASTEXITCODE -ne 0) {
        throw "Code signing failed for $FilePath (exit code $LASTEXITCODE)."
    }
}

Write-Host '=== AetherDeck Installer Build ===' -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "Virtual environment not found at $venvPython. Run 'python -m venv .venv' and install requirements.txt first."
}
if (-not (Test-Path -LiteralPath $specFile)) {
    throw "PyInstaller spec not found at $specFile."
}

Write-Host '[1/5] Running pytest smoke checks...' -ForegroundColor Cyan
& $venvPython -m pytest tests/test_tray_launcher.py tests/test_startup_options.py -q
if ($LASTEXITCODE -ne 0) {
    throw 'Smoke tests failed. Aborting installer build.'
}

Write-Host '[2/5] Checking PyInstaller and preparing application icon...' -ForegroundColor Cyan
if ($HarnessRoot) {
    $resolvedHarness = (Resolve-Path -LiteralPath $HarnessRoot).Path
    $harnessPkg = Join-Path $resolvedHarness 'backend\src\harness'
    if (-not (Test-Path -LiteralPath $harnessPkg)) {
        throw "HarnessRoot does not contain backend\src\harness: $resolvedHarness"
    }
    $harnessDist = Join-Path $resolvedHarness 'frontend\dist'
    $harnessFrontend = Join-Path $resolvedHarness 'frontend'
    if (-not (Test-Path -LiteralPath (Join-Path $harnessDist 'index.html'))) {
        Write-Host "Building Harness frontend dist in $harnessFrontend ..." -ForegroundColor Cyan
        & npm --prefix $harnessFrontend run build
        if ($LASTEXITCODE -ne 0) {
            throw "Harness frontend build failed (exit code $LASTEXITCODE)."
        }
    }
    $env:AETHERDECK_HARNESS_ROOT = $resolvedHarness
    Write-Host "Bundling Personal Agent Harness from: $resolvedHarness" -ForegroundColor Cyan
}
& $venvPython -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed in .venv. Install it with: .\.venv\Scripts\python.exe -m pip install pyinstaller"
}
& $venvPython -c "from pathlib import Path; from scripts.tray_launcher import generate_tray_icon; generate_tray_icon(Path('.state/private/aetherdeck.ico'))"
if ($LASTEXITCODE -ne 0) {
    throw 'Failed to generate aetherdeck.ico.'
}

Write-Host '[3/5] Building single-file AetherDeck.exe...' -ForegroundColor Cyan
& $venvPython -m PyInstaller --noconfirm --clean $specFile
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed (exit code $LASTEXITCODE)."
}
if (-not (Test-Path -LiteralPath $distExe)) {
    throw "Expected PyInstaller output missing: $distExe"
}

if ($SignCertThumbprint) {
    Invoke-CodeSign -FilePath $distExe -Thumbprint $SignCertThumbprint -TimestampServer $TimestampUrl
}

$artifacts = @($distExe)

if ($WithInstaller -and -not $SkipInno) {
    Write-Host '[4/5] Building Inno Setup installer...' -ForegroundColor Cyan
    $iscc = Resolve-Iscc
    if (-not $iscc) {
        throw 'ISCC.exe (Inno Setup 6) not found. Install Inno Setup 6 or rerun with -SkipInno.'
    }
    if (-not (Test-Path -LiteralPath $issFile)) {
        throw "Inno Setup script not found at $issFile."
    }
    & $iscc "/DMyAppVersion=$Version" $issFile
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compilation failed (exit code $LASTEXITCODE)."
    }
    if (-not (Test-Path -LiteralPath $setupExe)) {
        throw "Expected installer output missing: $setupExe"
    }
    if ($SignCertThumbprint) {
        Invoke-CodeSign -FilePath $setupExe -Thumbprint $SignCertThumbprint -TimestampServer $TimestampUrl
    }
    $artifacts += $setupExe
}
else {
    Write-Host '[4/5] Skipping Inno Setup build (-SkipInno specified).' -ForegroundColor Yellow
}

Write-Host '[5/5] Build artifacts ready:' -ForegroundColor Green
foreach ($artifact in $artifacts) {
    $info = Get-Item -LiteralPath $artifact
    $hash = (Get-FileHash -LiteralPath $artifact -Algorithm SHA256).Hash
    $sizeMb = [Math]::Round($info.Length / 1MB, 2)
    Write-Host ("  - {0} ({1} MB)  SHA256: {2}" -f $info.FullName, $sizeMb, $hash)
}
