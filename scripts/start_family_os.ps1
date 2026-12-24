# Start Family OS hidden, without a terminal that has to stay open.
# Defaults run on this computer only. For phones on home Wi-Fi:
#   .\scripts\start_family_os.ps1 -HostAddress 0.0.0.0 -PasscodeFile data\passcode.txt
param(
    [int]$Port = 8765,
    [string]$Db = 'data/family_os.db',
    [string]$HostAddress = '127.0.0.1',
    [string]$PasscodeFile = '',
    [string]$CertFile = '',   # with -KeyFile: serve https, which phones need for the microphone
    [string]$KeyFile = '',
    [string[]]$Cameras = @(),  # 'entryway=rtsp://...', 'laundry room=D:\frames\laundry' ; saved without review
    [int]$CameraEvery = 300,
    [switch]$NoVoice           # skip starting the speech model (Talk button and model voice; about 3 GB of graphics memory)
)
$root = Split-Path -Parent $PSScriptRoot
if (-not $NoVoice -and (Test-Path (Join-Path $root 'tools\llama.cpp\llama-server.exe'))) { & (Join-Path $PSScriptRoot 'start_voice.ps1') }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
    "Port $Port is already in use. Not starting a second copy against the same database."
    exit 0
}
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$arguments = @('-u', '-m', 'family_os.server', '--host', $HostAddress, '--port', $Port, '--db', "`"$Db`"")
if ($PasscodeFile) { $arguments += @('--passcode-file', "`"$PasscodeFile`"") }
if ($CertFile) { $arguments += @('--cert-file', "`"$CertFile`"", '--key-file', "`"$KeyFile`"") }
foreach ($camera in $Cameras) { $arguments += @('--camera', "`"$camera`"") }
if ($Cameras) { $arguments += @('--camera-every', $CameraEvery) }
$env:FAMILY_OS_PROVIDER = 'ollama'
$process = Start-Process -FilePath (Get-Command python).Source -ArgumentList $arguments -WorkingDirectory $root `
    -RedirectStandardOutput (Join-Path $logs 'server.stdout.log') -RedirectStandardError (Join-Path $logs 'server.stderr.log') `
    -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 3
if ($process.HasExited) {
    'Family OS did not start:'
    Get-Content (Join-Path $logs 'server.stderr.log') -Tail 5
    exit 1
}
"Family OS is running (process $($process.Id)) at $(if ($CertFile) { 'https' } else { 'http' })://${HostAddress}:$Port/"
