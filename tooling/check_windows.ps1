param()

$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'This check entry point requires native Windows.' }

$repositoryRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$requiredCommands = @('cargo', 'node', 'uv')
foreach ($name in $requiredCommands) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "Required executable not found: $name"
    }
}

Push-Location -LiteralPath $repositoryRoot
try {
    Write-Host '[1/5] Rust formatting'
    & cargo fmt -p kadasta-protocol -p kadasta-core -p kadasta-runtime -- --check
    if ($LASTEXITCODE -ne 0) { throw 'Rust formatting check failed.' }

    Write-Host '[2/5] Rust tests'
    & cargo test --locked -p kadasta-protocol -p kadasta-core -p kadasta-runtime
    if ($LASTEXITCODE -ne 0) { throw 'Rust tests failed.' }

    Write-Host '[3/5] Node wire/module tests'
    $nodeTests = @(Get-ChildItem -LiteralPath (Join-Path $repositoryRoot 'tests') -Recurse -File -Filter '*.test.mjs' | Sort-Object FullName | ForEach-Object { $_.FullName })
    if ($nodeTests.Count -eq 0) { throw 'No Node test files were discovered.' }
    & node --experimental-vm-modules --test @nodeTests
    if ($LASTEXITCODE -ne 0) { throw 'Node tests failed.' }

    Write-Host '[4/5] Branding tests'
    & uv run --no-project --with pytest==8.4.2 python -B -m pytest -q -p no:cacheprovider tests/branding/test_omni_rebrand.py
    if ($LASTEXITCODE -ne 0) { throw 'Branding tests failed.' }

    Write-Host '[5/5] Architecture checks'
    & uv run --no-project --with jsonschema==4.25.1 python -B tooling/check_architecture.py
    if ($LASTEXITCODE -ne 0) { throw 'Architecture checks failed.' }

    Write-Host 'Fast Windows checks passed.'
}
finally {
    Pop-Location
}
