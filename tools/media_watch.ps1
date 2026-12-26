param(
    [Parameter(Mandatory = $true)][string]$OutFile,
    [int]$MaxSeconds = 0,
    [string]$LogFile = ""
)

$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Write-Log($msg) {
    if ($LogFile -ne "") {
        try { [System.IO.File]::AppendAllText($LogFile, ("{0} {1}`r`n" -f (Get-Date -Format "HH:mm:ss"), $msg), (New-Object System.Text.UTF8Encoding($false))) } catch { }
    }
}

$started = Get-Date
Write-Log "start, out=$OutFile"

try {
    if ([System.IO.File]::Exists($OutFile)) {
        $age = ((Get-Date) - (Get-Item -LiteralPath $OutFile).LastWriteTime).TotalSeconds
        if ($age -lt 5) {
            Write-Log "another watcher is alive, exit"
            exit 0
        }
    }
} catch { }

Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($op, $type) {
    $task = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(4000) | Out-Null
    return $task.Result
}

$mgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$propsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime]
$manager = Await ($mgrType::RequestAsync()) $mgrType
$utf8 = New-Object System.Text.UTF8Encoding($false)

while ($true) {
    if ($MaxSeconds -gt 0 -and ((Get-Date) - $started).TotalSeconds -ge $MaxSeconds) { break }
    $line = "-`t-`t-`t-`t0`t0"
    try {
        $sessions = @($manager.GetSessions())
        $chosen = $null
        $chosenTitle = ""
        foreach ($s in $sessions) {
            $title = ""
            try {
                $info = Await ($s.TryGetMediaPropertiesAsync()) $propsType
                $title = $info.Title
            } catch { }
            if ([string]::IsNullOrWhiteSpace($title)) { continue }
            $status = "unknown"
            try { $status = $s.GetPlaybackInfo().PlaybackStatus.ToString().ToLower() } catch { }
            if ($status -eq "playing") { $chosen = $s; $chosenTitle = $title; break }
            if ($null -eq $chosen) { $chosen = $s; $chosenTitle = $title }
        }
        if ($null -ne $chosen) {
            $app = ""
            try { $app = $chosen.SourceAppUserModelId } catch { }
            $artist = ""
            try {
                $info2 = Await ($chosen.TryGetMediaPropertiesAsync()) $propsType
                $artist = $info2.Artist
            } catch { }
            $status = "unknown"
            try { $status = $chosen.GetPlaybackInfo().PlaybackStatus.ToString().ToLower() } catch { }
            $pos = 0.0
            $dur = 0.0
            try {
                $tl = $chosen.GetTimelineProperties()
                $pos = [math]::Round($tl.Position.TotalSeconds, 2)
                $dur = [math]::Round($tl.EndTime.TotalSeconds, 2)
            } catch { }
            $line = "{0}`t{1}`t{2}`t{3}`t{4}`t{5}" -f $app, $status, $chosenTitle, $artist, $pos, $dur
        }
    } catch {
        try { $manager = Await ($mgrType::RequestAsync()) $mgrType } catch { }
    }
    try {
        [System.IO.File]::WriteAllText($OutFile, $line, $utf8)
    } catch {
        Write-Log ("write fail: " + $_.Exception.Message)
    }
    Start-Sleep -Milliseconds 350
}
