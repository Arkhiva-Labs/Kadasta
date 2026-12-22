param([string]$Archive, [string]$SevenZip = 'C:\Program Files\7-Zip\7z.exe')
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'This build entry point qualifies native Windows only.' }
$repositoryRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
Push-Location -LiteralPath $repositoryRoot
try {
    & cargo build --locked --release -p kadasta-core -p kadasta-runtime
    if ($LASTEXITCODE -ne 0) { throw 'Rust broker build failed.' }
    $prepareArguments = @('tooling/stage0/prepare_windows.py', '--seven-zip', $SevenZip)
    if ($Archive) { $prepareArguments += @('--archive', $Archive) }
    & uv run --no-project python @prepareArguments
    if ($LASTEXITCODE -ne 0) { throw 'Pinned runtime assembly failed.' }
    $pin = Get-Content -LiteralPath 'upstream/firefox-esr.lock.json' -Raw | ConvertFrom-Json
    $binary = Join-Path $repositoryRoot "dist/kadasta-win64-$($pin.release)/kadasta-host.exe"
    $signature = Get-AuthenticodeSignature -LiteralPath $binary
    $productInfo = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($binary)
    if ($signature.Status -ne 'NotSigned' -or $productInfo.ProductName -ne 'Kadasta') {
        throw 'Expected an unsigned Kadasta development product with Kadasta native metadata.'
    }
    Write-Output "Native development host assembled: $binary"
    Write-Output ("Kadasta launcher: " + (Join-Path (Split-Path -Parent $binary) 'Kadasta.exe'))
} finally {
    Pop-Location
}
