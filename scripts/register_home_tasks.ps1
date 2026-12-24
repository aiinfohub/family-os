# Run once, yourself, to make Family OS start when you sign in to Windows and
# back itself up every night. It adds two entries to Windows Task Scheduler:
# "Family OS" and "Family OS backup". Remove them there to undo this.
#   .\scripts\register_home_tasks.ps1 -BackupDest D:\FamilyOS-backups
param(
    [Parameter(Mandatory)][string]$BackupDest,
    [int]$Port = 8765,
    [string]$Db = 'data/family_os.db',
    [string]$HostAddress = '127.0.0.1',
    [string]$PasscodeFile = ''
)
$root = Split-Path -Parent $PSScriptRoot
$start = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\start_family_os.ps1`" -Port $Port -Db `"$Db`" -HostAddress $HostAddress"
if ($PasscodeFile) { $start += " -PasscodeFile `"$PasscodeFile`"" }
Register-ScheduledTask -TaskName 'Family OS' -Force `
    -Action (New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $start -WorkingDirectory $root) `
    -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME) | Out-Null
# -StartWhenAvailable: a backup missed while the computer was off runs at the next start.
Register-ScheduledTask -TaskName 'Family OS backup' -Force `
    -Action (New-ScheduledTaskAction -Execute (Get-Command python).Source -Argument "-m scripts.backup --db `"$Db`" --dest `"$BackupDest`"" -WorkingDirectory $root) `
    -Trigger (New-ScheduledTaskTrigger -Daily -At 3am) `
    -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable) | Out-Null
"Registered 'Family OS' (starts at sign-in) and 'Family OS backup' (nightly, 14 kept in $BackupDest)."
