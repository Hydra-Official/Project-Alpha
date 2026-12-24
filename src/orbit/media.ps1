# Orbit's Windows media helper. It prints a JSON snapshot of the system media sessions whenever one
# changes, and runs the JSON commands Orbit writes to stdin, one per line. It exits when stdin closes.
$ErrorActionPreference = 'Stop'
# Progress records from Add-Type would otherwise reach the host's output.
$ProgressPreference = 'SilentlyContinue'
# Without this, Windows PowerShell 5.1 can serialize a list as {"value": [...], "Count": n}.
try { Remove-TypeData -TypeName System.Array } catch { }
$utf8 = [System.Text.UTF8Encoding]::new($false)
$out = [System.IO.StreamWriter]::new([Console]::OpenStandardOutput(), $utf8)
$out.AutoFlush = $true
$out.NewLine = "`n"
$commands = 'Play', 'Pause', 'PlayPause', 'Next', 'Previous', 'Seek'
$media = @{}

function Write-Message($value) {
    $out.WriteLine((ConvertTo-Json -InputObject $value -Compress -Depth 4))
}

function Stop-Helper($message) {
    Write-Message ([pscustomobject]@{'error' = $message})
    exit 1
}

# WinRT methods return IAsyncOperation<T>. AsTask turns one into a task that can wait with a timeout.
function Wait-Operation($operation, [Type]$type, [int]$timeout) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    if ($task.Wait($timeout)) { $task.Result }
}

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Length -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    $managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
    $mediaType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime]
    $manager = Wait-Operation ($managerType::RequestAsync()) $managerType 5000
} catch {
    $manager = $null
}
if (-not $manager) { Stop-Helper 'Media controls unavailable' }

function Read-Session($session, [int]$index, $titles) {
    $app = [string]$session.SourceAppUserModelId
    $info = $session.GetPlaybackInfo()
    $controls = $info.Controls
    $timeline = $session.GetTimelineProperties()
    # Keep the last titles when an app is slow to answer, so the panel does not flicker.
    $key = "$index $app"
    $properties = $media[$key]
    try {
        $fresh = Wait-Operation ($session.TryGetMediaPropertiesAsync()) $mediaType 1000
        if ($fresh) { $properties = $fresh }
    } catch { }
    $titles[$key] = $properties
    # PlaybackRate is nullable. Orbit treats a missing rate as normal speed.
    $rate = $null
    try { if ($null -ne $info.PlaybackRate) { $rate = [double]$info.PlaybackRate } } catch { }
    $artist = [string]$properties.Artist
    if (-not $artist) { $artist = [string]$properties.AlbumArtist }
    [pscustomobject]@{
        'app' = $app
        'index' = $index
        'status' = [int]$info.PlaybackStatus
        'title' = [string]$properties.Title
        'artist' = $artist
        'play' = [bool]$controls.IsPlayEnabled
        'pause' = [bool]$controls.IsPauseEnabled
        'toggle' = [bool]$controls.IsPlayPauseToggleEnabled
        'next' = [bool]$controls.IsNextEnabled
        'previous' = [bool]$controls.IsPreviousEnabled
        'seek' = [bool]$controls.IsPlaybackPositionEnabled
        'rate' = $rate
        'start' = $timeline.StartTime.Ticks
        'end' = $timeline.EndTime.Ticks
        'position' = $timeline.Position.Ticks
        'minSeek' = $timeline.MinSeekTime.Ticks
        'maxSeek' = $timeline.MaxSeekTime.Ticks
        # Position is current as of this time. Orbit extrapolates from it while playing.
        'updated' = $timeline.LastUpdatedTime.ToUnixTimeMilliseconds()
    }
}

function Get-Snapshot {
    $titles = @{}
    $sessions = @($manager.GetSessions())
    $list = @(for ($i = 0; $i -lt $sessions.Length; $i++) {
        try { Read-Session $sessions[$i] $i $titles } catch { }
    })
    $script:media = $titles
    $current = $manager.GetCurrentSession()
    $app = ''
    if ($current) { $app = [string]$current.SourceAppUserModelId }
    ConvertTo-Json -InputObject ([pscustomobject]@{'current' = $app; 'sessions' = $list}) -Compress -Depth 4
}

function Invoke-MediaCommand($text) {
    $command = ConvertFrom-Json $text
    $name = [string]$command.cmd
    if ($commands -cnotcontains $name -or ($name -ceq 'Seek' -and $null -eq $command.ticks)) { return }
    $sessions = @($manager.GetSessions())
    $index = $command.index
    # One app can own several sessions, so prefer the one at the index Orbit saw.
    if (($index -is [int] -or $index -is [long]) -and $index -ge 0 -and $index -lt $sessions.Length -and
        $sessions[$index].SourceAppUserModelId -ceq $command.app) {
        $session = $sessions[$index]
    } else {
        $session = $sessions | Where-Object { $_.SourceAppUserModelId -ceq $command.app } | Select-Object -First 1
    }
    $accepted = $false
    if ($session) {
        try {
            $accepted = switch -CaseSensitive ($name) {
                'Play' { Wait-Operation ($session.TryPlayAsync()) ([bool]) 2000 }
                'Pause' { Wait-Operation ($session.TryPauseAsync()) ([bool]) 2000 }
                'PlayPause' { Wait-Operation ($session.TryTogglePlayPauseAsync()) ([bool]) 2000 }
                'Next' { Wait-Operation ($session.TrySkipNextAsync()) ([bool]) 2000 }
                'Previous' { Wait-Operation ($session.TrySkipPreviousAsync()) ([bool]) 2000 }
                'Seek' { Wait-Operation ($session.TryChangePlaybackPositionAsync([long]$command.ticks)) ([bool]) 2000 }
            }
        } catch { }
    }
    if (-not $accepted) {
        Write-Message ([pscustomobject]@{'rejected' = $name; 'app' = [string]$command.app; 'index' = $index})
    }
}

# Console.In reads synchronously in .NET Framework, so keep one pending ReadLineAsync and poll it.
$reader = [System.IO.StreamReader]::new([Console]::OpenStandardInput(), $utf8)
$pending = $reader.ReadLineAsync()
$last = ''
$quick = 0
try {
    while ($true) {
        $snapshot = Get-Snapshot
        if ($snapshot -cne $last) {
            $out.WriteLine($snapshot)
            $last = $snapshot
        }
        # Check more often for two seconds after a command, so the panel follows it quickly.
        $timeout = 1000
        if ($quick -gt 0) {
            $timeout = 250
            $quick--
        }
        if ($pending.Wait($timeout)) {
            # A null line means Orbit closed stdin.
            if ($null -eq $pending.Result) { break }
            # Stray output would reach stdout through the PowerShell host and corrupt the JSON lines.
            try { $null = Invoke-MediaCommand $pending.Result } catch { }
            $quick = 8
            $pending = $reader.ReadLineAsync()
        }
    }
} catch {
    Stop-Helper 'Media controls stopped'
}
