# Offline CI (no GX Works3, no host): unit tests + docs drift + registry check + sweep.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File tools\offline_ci.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw "Python not found: $py" }
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = $root
$failures = @()

Push-Location $root
try {
    Write-Output '== unit tests'
    & $py -W ignore -m unittest discover -s tests -t .
    if ($LASTEXITCODE -ne 0) { $failures += 'unittest' }

    Write-Output '== check_docs'
    & $py tools\check_docs.py
    if ($LASTEXITCODE -ne 0) { $failures += 'check_docs' }

    Write-Output '== caps --check'
    & $py -m gxw3ctl caps --check
    if ($LASTEXITCODE -ne 0) { $failures += 'caps --check' }

    Write-Output '== evidence sweep'
    & $py -W ignore tools\evidence_sweep.py
    if ($LASTEXITCODE -ne 0) { $failures += 'evidence_sweep' }
} finally {
    Pop-Location
}
if ($failures.Count -gt 0) {
    Write-Error ("offline CI failed: " + ($failures -join ', '))
    exit 1
}
Write-Output 'offline CI: OK'
exit 0
