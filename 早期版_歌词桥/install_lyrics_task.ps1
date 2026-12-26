$ErrorActionPreference = 'Stop'

$pythonPath = 'python.exe'
$scriptPath = Join-Path $PSScriptRoot 'lyrics_bridge.py'
$command = "& '$pythonPath' '$scriptPath'"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "' + $command + '"') -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName 'CodexLyricsBridge' `
    -Description 'Push the desktop lyrics and playback status to the voice device screen.' `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Force |
    Select-Object TaskName, State |
    Format-Table -AutoSize
