# Make a home-only https certificate so phones may use the microphone on the Family OS page.
# It is self-signed: each phone shows a one-time warning, then "Advanced > Proceed".
# Run again if this computer's home address changes. Files stay in data\ and are never served.
$root = Split-Path -Parent $PSScriptRoot
$openssl = (Get-Command openssl -ErrorAction SilentlyContinue).Source
if (-not $openssl) { $openssl = 'C:\Program Files\Git\usr\bin\openssl.exe' }
if (-not (Test-Path $openssl)) { 'openssl was not found (it ships with Git for Windows).'; exit 1 }
$addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '169.254.*' } | ForEach-Object { "IP:$($_.IPAddress)" })
$names = (@("DNS:localhost", "DNS:$env:COMPUTERNAME") + $addresses) -join ','
$cert = Join-Path $root 'data\home-cert.pem'
$key = Join-Path $root 'data\home-key.pem'
& $openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj '/CN=Family OS home' -addext "subjectAltName=$names" -keyout $key -out $cert 2>$null
if (-not (Test-Path $cert)) { 'The certificate was not created.'; exit 1 }
"Created $cert for: $names"
"Start with: .\scripts\start_family_os.ps1 -HostAddress 0.0.0.0 -PasscodeFile data\passcode.txt -CertFile data\home-cert.pem -KeyFile data\home-key.pem"
