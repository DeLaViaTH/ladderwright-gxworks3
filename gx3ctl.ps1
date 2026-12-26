# Run gxw3ctl through a host started at this shell's integrity level.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File gx3ctl.ps1 <command> ...
param(
    [Parameter(ValueFromRemainingArguments = $true)] [string[]]$CliArgs
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$HostExe = $env:GX3CTL_HOST
$Python = $env:GX3CTL_PYTHON

if (-not $HostExe) {
    $installDir = Join-Path $env:LOCALAPPDATA 'gx3host'
    $installed = Join-Path $installDir 'Gxw3Host.exe'
    $source = Join-Path $root 'bin\Gxw3Host.exe'
    if (-not (Test-Path -LiteralPath $installed)) {
        if (-not (Test-Path -LiteralPath $source)) { throw "Build the host first: $source" }
        New-Item -ItemType Directory -Force -Path $installDir | Out-Null
        Copy-Item -LiteralPath $source -Destination $installed -Force
    } elseif ((Test-Path -LiteralPath $source) -and (Get-Item -LiteralPath $source).LastWriteTimeUtc -gt (Get-Item -LiteralPath $installed).LastWriteTimeUtc) {
        Copy-Item -LiteralPath $source -Destination $installed -Force
    }
    $HostExe = $installed
}
if (-not (Test-Path -LiteralPath $HostExe)) { throw "Host executable not found: $HostExe" }
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }

$guid = [Guid]::NewGuid().ToString('N')
# Per-launch token: the listening host accepts a connection only after
# {"op":"hello","token":...} (the Python host client sends it from this env var).
$token = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
$portFile = Join-Path $env:TEMP ("gx3port_$guid.txt")
$outLog = Join-Path $env:TEMP ("gx3host_$guid.out.log")
$errLog = Join-Path $env:TEMP ("gx3host_$guid.err.log")
$proc = Start-Process -FilePath $HostExe -ArgumentList @('--listen', $portFile, '--token', $token) -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog

$port = ''
$deadline = (Get-Date).AddSeconds(20)
while (-not (Test-Path -LiteralPath $portFile)) {
    if ($proc.HasExited) { throw "host exited with code $($proc.ExitCode)" }
    if ((Get-Date) -gt $deadline) { throw 'timed out waiting for host port file' }
    Start-Sleep -Milliseconds 50
}
$port = (Get-Content -LiteralPath $portFile -Raw).Trim()

$env:GXW3HOST_PORT = $port
$env:GXW3HOST_TOKEN = $token
$env:PYTHONPATH = $root
$env:PYTHONUTF8 = '1'
$code = 0
try {
    Push-Location $root
    if ($env:GX3CTL_ENTRY) {
        & $Python $env:GX3CTL_ENTRY @CliArgs
    } else {
        & $Python -m gxw3ctl @CliArgs
    }
    $code = $LASTEXITCODE
} finally {
    Pop-Location
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $client.Connect('127.0.0.1', [int]$port)
        $stream = $client.GetStream()
        $writer = New-Object System.IO.StreamWriter($stream, (New-Object System.Text.UTF8Encoding($false)))
        $writer.AutoFlush = $true
        $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
        $writer.WriteLine('{"op":"hello","token":"' + $token + '"}')
        $null = $reader.ReadLine()
        $writer.WriteLine('{"op":"shutdown"}')
        $null = $reader.ReadLine()
        $client.Close()
    } catch { }
    Remove-Item -LiteralPath $portFile -ErrorAction SilentlyContinue
    if (-not $proc.HasExited) {
        try { [void]$proc.WaitForExit(5000) } catch { }
        if (-not $proc.HasExited) { try { $proc.Kill() } catch { } }
    }
    $errText = ''
    if (Test-Path -LiteralPath $errLog) { $errText = (Get-Content -LiteralPath $errLog -Raw -ErrorAction SilentlyContinue) }
    if ($errText -and $errText.Trim()) { [Console]::Error.WriteLine($errText) }
    Remove-Item -LiteralPath $outLog, $errLog -ErrorAction SilentlyContinue
}
exit $code
