# Windows Task Scheduler (optional): start the supervisor at logon.
# Run in PowerShell from the repo folder:  powershell -ExecutionPolicy Bypass -File extras\windows\register-task.ps1
# Remove:  Unregister-ScheduledTask -TaskName megabooker -Confirm:$false
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$exe = Join-Path $repo ".venv\Scripts\megabooker.exe"
$cfg = Join-Path $repo "config.toml"
$action = New-ScheduledTaskAction -Execute $exe -Argument "--config `"$cfg`" arm" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Days 30)
Register-ScheduledTask -TaskName "megabooker" -Action $action -Trigger $trigger -Settings $settings -Description "megabooker supervisor"
Write-Host "registered; it starts at your next logon (or: Start-ScheduledTask -TaskName megabooker)"
