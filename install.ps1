# Build + install the x86 GX Works3 Open Interface host.
# Run from an elevated-capable / medium-integrity Windows shell.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
New-Item -ItemType Directory -Force -Path (Join-Path $root 'bin') | Out-Null

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) { throw "csc.exe not found: $csc" }
$bin = Join-Path $root 'bin\Gxw3Host.exe'
& $csc /nologo /target:exe /platform:x86 /unsafe /optimize+ "/out:$bin" `
    /reference:System.Web.Extensions.dll (Join-Path $root 'host\Gxw3Host.cs')
if ($LASTEXITCODE -ne 0) { throw "csc failed: $LASTEXITCODE" }

$installDir = Join-Path $env:LOCALAPPDATA 'gx3host'
New-Item -ItemType Directory -Force -Path $installDir | Out-Null
$installed = Join-Path $installDir 'Gxw3Host.exe'
Copy-Item -LiteralPath $bin -Destination $installed -Force
Write-Output $installed
