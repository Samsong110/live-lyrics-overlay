param(
    [string]$AppFilter = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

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

$managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$manager = Await ($managerType::RequestAsync()) $managerType

foreach ($s in $manager.GetSessions()) {
    try {
        $app = $s.SourceAppUserModelId
    } catch { $app = "" }
    try {
        $info = Await ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime])
        $title = $info.Title
        $artist = $info.Artist
    } catch {
        $title = ""
        $artist = ""
    }
    try {
        $status = $s.GetPlaybackInfo().PlaybackStatus.ToString().ToLower()
    } catch { $status = "unknown" }
    try {
        $tl = $s.GetTimelineProperties()
        $pos = [math]::Round($tl.Position.TotalSeconds, 2)
        $dur = [math]::Round($tl.EndTime.TotalSeconds, 2)
    } catch {
        $pos = 0
        $dur = 0
    }
    if ($AppFilter -ne "" -and ($app -notlike "*$AppFilter*")) { continue }
    "{0}`t{1}`t{2}`t{3}`t{4}`t{5}" -f $app, $status, $title, $artist, $pos, $dur
}
