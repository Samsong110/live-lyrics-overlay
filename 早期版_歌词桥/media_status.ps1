$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]

function Await([object]$WinRtTask, [Type]$ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$manager = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])

foreach ($session in $manager.GetSessions()) {
    $info = Await ($session.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
    $playback = $session.GetPlaybackInfo()
    $status = if ($null -ne $playback) { $playback.PlaybackStatus.ToString() } else { 'Unknown' }
    $title = if ($null -ne $info) { $info.Title } else { '' }
    $artist = if ($null -ne $info) { $info.Artist } else { '' }
    $tl = $session.GetTimelineProperties()
    $pos = 0.0
    $end = 0.0
    if ($null -ne $tl) {
        $pos = $tl.Position.TotalSeconds
        $end = $tl.EndTime.TotalSeconds
    }
    Write-Output ("{0}`t{1}`t{2}`t{3}`t{4}`t{5}" -f $session.SourceAppUserModelId, $status, $title, $artist, [math]::Round($pos, 1), [math]::Round($end, 1))
}
