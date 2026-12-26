param(
    [Parameter(Mandatory = $true)][string]$Action,
    [string]$LogFile = ""
)

$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-Log($msg) {
    if ($LogFile -ne "") {
        try { [System.IO.File]::AppendAllText($LogFile, ("{0} {1}`r`n" -f (Get-Date -Format "HH:mm:ss"), $msg), (New-Object System.Text.UTF8Encoding($false))) } catch { }
    }
}

Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($op, $type) {
    $task = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(5000) | Out-Null
    return $task.Result
}

$mgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$propsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime]

$manager = $null
try {
    $manager = Await ($mgrType::RequestAsync()) $mgrType
} catch {
    Write-Log ("manager fail: " + $_.Exception.Message)
    Write-Output "NO_MANAGER"
    exit 1
}

# 选择播放器：优先正在播放的，其次第一个有歌名的（暂停时也能切歌）
$chosen = $null
try {
    foreach ($s in @($manager.GetSessions())) {
        $title = ""
        try {
            $info = Await ($s.TryGetMediaPropertiesAsync()) $propsType
            $title = $info.Title
        } catch { }
        if ([string]::IsNullOrWhiteSpace($title)) { continue }
        $status = "unknown"
        try { $status = $s.GetPlaybackInfo().PlaybackStatus.ToString().ToLower() } catch { }
        if ($status -eq "playing") { $chosen = $s; break }
        if ($null -eq $chosen) { $chosen = $s }
    }
} catch {
    Write-Log ("sessions fail: " + $_.Exception.Message)
}

if ($null -eq $chosen) {
    Write-Output "NO_SESSION"
    exit 2
}

$result = $false
try {
    switch ($Action) {
        "next" { $result = Await ($chosen.TrySkipNextAsync()) ([bool]) }
        "prev" { $result = Await ($chosen.TrySkipPreviousAsync()) ([bool]) }
        "toggle" { $result = Await ($chosen.TryTogglePlayPauseAsync()) ([bool]) }
        default {
            Write-Output "BAD_ACTION"
            exit 3
        }
    }
} catch {
    Write-Log ($Action + " fail: " + $_.Exception.Message)
    Write-Output ("ERR " + $_.Exception.Message)
    exit 4
}

Write-Log ("$Action -> $result")
if ($result) { Write-Output "OK" } else { Write-Output "REFUSED" }
