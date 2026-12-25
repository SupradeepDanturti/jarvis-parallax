param(
    [string]$AppRoot = '',
    [string]$ExePath = ''
)
$ErrorActionPreference = 'Stop'
$projectPath = if ($AppRoot) { $AppRoot } else { Split-Path -Parent $PSScriptRoot }
Set-Location -LiteralPath $projectPath
$privatePath = Join-Path $projectPath '.state\private'
New-Item -ItemType Directory -Path $privatePath -Force | Out-Null
$accountSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls $privatePath /inheritance:r /grant:r "*${accountSid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F'
if ($LASTEXITCODE -ne 0) { throw 'Protect the private folder before enabling HTTPS.' }
if ($ExePath) {
    $proc = Start-Process -FilePath $ExePath -ArgumentList '--bootstrap-tls' -WorkingDirectory $projectPath -Wait -PassThru -WindowStyle Hidden
    if ($proc.ExitCode -ne 0) { throw "Certificate generation failed (exit code $($proc.ExitCode))." }
} else {
    & (Join-Path $projectPath '.venv\Scripts\python.exe') -m backend.tls
    if ($LASTEXITCODE -ne 0) { throw 'Certificate generation failed.' }
}
$certificate = Join-Path $projectPath '.state\private\tls\G16 Dashboard CA.cer'
if (-not (Test-Path -LiteralPath $certificate)) { throw "Certificate was not created: $certificate" }
$certObject = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($certificate)
$alreadyTrusted = Get-ChildItem -Path 'Cert:\CurrentUser\Root' | Where-Object { $_.Thumbprint -eq $certObject.Thumbprint }
if (-not $alreadyTrusted) {
    try {
        Import-Certificate -FilePath $certificate -CertStoreLocation 'Cert:\CurrentUser\Root' | Select-Object Subject,Thumbprint
    } catch {
        Write-Warning "Skipped CurrentUser Root CA import: $_"
    }
}
Write-Host 'HTTPS prepared. Restart the dashboard task to enable it.'
Write-Host 'Install G16 Dashboard CA.cer from Downloads on the Redmi as a CA certificate, then use https:// URLs.'
