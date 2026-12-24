# Start the local speech model (LFM3-Audio in llama.cpp) hidden, on this computer only.
# Family OS talks to it at http://127.0.0.1:8090; phones never reach it directly.
# Everything it needs lives in tools\ inside this project. Stop it with:
#   Stop-Process -Name llama-server
param([int]$Port = 8090)
$root = Split-Path -Parent $PSScriptRoot
# A connection attempt, because Get-NetTCPConnection does not list llama-server's listener on this machine.
$probe = New-Object Net.Sockets.TcpClient
$busy = try { $probe.ConnectAsync('127.0.0.1', $Port).Wait(500) } catch { $false }
$probe.Close()
if ($busy) {
    "Port $Port is already in use; the voice model is probably running."
    exit 0
}
$exe = Join-Path $root 'tools\llama.cpp\llama-server.exe'
$model = Join-Path $root 'tools\models\LFM3-Audio-2B-Q8_0.gguf'
$audio = Join-Path $root 'tools\models\mmproj-LFM3-Audio-2B-Q8_0.gguf'
foreach ($file in $exe, $model, $audio) { if (-not (Test-Path $file)) { "Missing $file"; exit 1 } }
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
# One short conversation slot keeps graphics memory small so the main model still has room.
$arguments = @('-m', "`"$model`"", '-mm', "`"$audio`"", '--temp', '0', '--host', '127.0.0.1', '--port', $Port, '-ngl', '99', '-c', '8192', '-np', '1')
$process = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $root `
    -RedirectStandardOutput (Join-Path $logs 'voice.stdout.log') -RedirectStandardError (Join-Path $logs 'voice.stderr.log') `
    -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 5
if ($process.HasExited) {
    'The voice model did not start:'
    Get-Content (Join-Path $logs 'voice.stderr.log') -Tail 5
    exit 1
}
"Voice model is running (process $($process.Id)) at http://127.0.0.1:$Port/"
