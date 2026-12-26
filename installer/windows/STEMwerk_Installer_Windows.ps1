param(
    [string]$RuntimeBase = "",
    [switch]$CleanRuntime,
    [switch]$BundledRuntime,
    [switch]$OfflineBundledAllmodels,
    # Component selection from the wizard. Empty keeps the installed selection.
    [string]$Components = "",
    [string]$Backend = "auto",
    [string]$ModelDir = "",
    [string]$ImportDir = "",
    # Read-only question from the wizard: would a run with these choices change
    # anything? Exit code 0 means no; nothing is written except $PlanOutput.
    [switch]$PlanOnly,
    [string]$PlanOutput = ""
)

$ErrorActionPreference = "SilentlyContinue"

function LogLine([string]$Message, [string]$Path) {
    if (-not [string]::IsNullOrWhiteSpace($Path)) {
        try {
            $stream = New-Object IO.FileStream($Path, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)
            $writer = New-Object IO.StreamWriter($stream, (New-Object System.Text.UTF8Encoding($false)))
            try { $writer.WriteLine($Message) } finally { $writer.Dispose() }
        } catch {
        }
    }
}

function Normalize-WindowsPath([string]$Path, [switch]$PreserveTrailingSeparator) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $Path }

    $value = $Path.Trim().Replace('/', '\')
    $hadTrailing = $value.EndsWith('\')
    $prefix = ""
    $rest = $value

    if ($value.StartsWith('\\?\UNC\')) {
        $prefix = '\\?\UNC\'
        $rest = $value.Substring($prefix.Length)
    } elseif ($value.StartsWith('\\?\')) {
        $prefix = '\\?\'
        $rest = $value.Substring($prefix.Length)
    } elseif ($value.StartsWith('\\')) {
        $prefix = '\\'
        $rest = $value.Substring(2)
    }

    $segments = @()
    foreach ($segment in ($rest -split '\\+')) {
        if ($segment -ne "") {
            $segments += $segment
        }
    }
    $normalized = $prefix + ($segments -join '\')

    if ($PreserveTrailingSeparator.IsPresent) {
        if ($hadTrailing -and -not $normalized.EndsWith('\')) {
            $normalized += '\'
        }
    } elseif ($normalized.Length -gt 3) {
        $normalized = $normalized.TrimEnd('\')
    }

    return $normalized
}

function Join-NormalizedWindowsPath([string]$BasePath, [string[]]$ChildParts) {
    $current = $BasePath
    foreach ($child in $ChildParts) {
        if ([string]::IsNullOrWhiteSpace($child)) { continue }
        if ([string]::IsNullOrWhiteSpace($current)) {
            $current = $child
        } else {
            $current = Join-Path $current $child
        }
    }
    return Normalize-WindowsPath $current
}

function Remove-TreeWithoutFollowingLinks([string]$Path) {
    # Windows PowerShell follows junctions in Remove-Item -Recurse.
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (-not $item) { return }
    try {
        if ($item.PSIsContainer) {
            if (-not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force) {
                    Remove-TreeWithoutFollowingLinks $child.FullName
                }
            }
            [IO.Directory]::Delete($item.FullName, $false)
        } else {
            if ($item.IsReadOnly) { $item.IsReadOnly = $false }
            [IO.File]::Delete($item.FullName)
        }
    } catch {
        return
    }
}

function Remove-ChildDirectory([string]$BasePath, [string]$ChildName) {
    if ([string]::IsNullOrWhiteSpace($BasePath)) { return $false }
    if ([string]::IsNullOrWhiteSpace($ChildName)) { return $false }
    $target = Join-Path $BasePath $ChildName
    if (-not (Test-Path -LiteralPath $target)) { return $false }
    Remove-TreeWithoutFollowingLinks $target
    return (-not (Test-Path -LiteralPath $target))
}

if ([string]::IsNullOrWhiteSpace($RuntimeBase)) {
    $localAppData = $env:LOCALAPPDATA
    if (-not [string]::IsNullOrWhiteSpace($localAppData)) {
        $RuntimeBase = Join-NormalizedWindowsPath $localAppData @("STEMwerk")
    }
}

if ([string]::IsNullOrWhiteSpace($RuntimeBase)) {
    exit 1
}

$RuntimeBase = Normalize-WindowsPath $RuntimeBase

$cleanRuntimeRequested = $CleanRuntime.IsPresent -or ($env:STEMWERK_CLEAN_RUNTIME -eq "1")

$stateDir = Join-NormalizedWindowsPath $RuntimeBase @("state")
$logDir = Join-NormalizedWindowsPath $RuntimeBase @("logs")
$stateFile = Join-NormalizedWindowsPath $stateDir @("bootstrap.env")
$logFile = Join-NormalizedWindowsPath $logDir @("bootstrap.log")

if ($cleanRuntimeRequested -and -not $PlanOnly) {
    # The model folder and the chosen components are the person's choices, not runtime state.
    $choices = @{}
    $runtimeTargets = @("state", "logs", ".venv", ".venv-gpu", "cache", "tmp", "temp", "bin", "ffmpeg", "python")
    foreach ($name in "model_dir.txt", "components.json") {
        $path = Join-Path $stateDir $name
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            try {
                $choices[$name] = [IO.File]::ReadAllBytes($path)
            } catch {
                # Unreadable choices are not thrown away: the state folder stays.
                $runtimeTargets = @($runtimeTargets | Where-Object { $_ -ne "state" })
            }
        }
    }
    foreach ($target in $runtimeTargets) {
        Remove-ChildDirectory -BasePath $RuntimeBase -ChildName $target | Out-Null
    }
    if ($choices.Count -gt 0) {
        New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
        foreach ($name in $choices.Keys) { [IO.File]::WriteAllBytes((Join-Path $stateDir $name), $choices[$name]) }
    }
}

if (-not $PlanOnly) {
    New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null

    # Clear previous run artifacts so UI log shows the current run only. The
    # bootstrap state stays: it records the installed backend and FFmpeg path.
    if (Test-Path -LiteralPath $logFile) { Remove-Item -LiteralPath $logFile -Force -ErrorAction SilentlyContinue }
}

$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$bootstrap = Join-NormalizedWindowsPath $scriptRoot @("STEMwerk_Bootstrap_Windows.ps1")
$setupScript = Join-NormalizedWindowsPath $scriptRoot @("_internal", "stemwerk_component_setup.py")
$resultFile = Join-NormalizedWindowsPath $stateDir @("installer_result.env")
$componentLog = Join-NormalizedWindowsPath $logDir @("components.log")
$eventFile = Join-NormalizedWindowsPath $logDir @("installer_events.jsonl")

function ConvertTo-WindowsCrtArgument([AllowNull()][string]$Value) {
    if ($null -eq $Value) { $Value = "" }
    if ($Value.IndexOf([char]0) -ge 0 -or $Value.IndexOf([char]13) -ge 0 -or $Value.IndexOf([char]10) -ge 0) {
        throw "Process arguments cannot contain NUL, CR, or LF."
    }
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($char in $Value.ToCharArray()) {
        if ($char -eq [char]92) {
            $backslashes++
        } elseif ($char -eq [char]34) {
            [void]$builder.Append(('\' * (2 * $backslashes + 1)))
            [void]$builder.Append('"')
            $backslashes = 0
        } else {
            [void]$builder.Append(('\' * $backslashes))
            [void]$builder.Append($char)
            $backslashes = 0
        }
    }
    [void]$builder.Append(('\' * (2 * $backslashes)))
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Write-InstallerResult([string]$Status, [string]$Reason, [string[]]$Ready, [string[]]$Failed, [string]$EffectiveBackend) {
    $lines = @(
        "STATUS=$Status",
        "STATUS_REASON=$Reason",
        "BACKEND=$EffectiveBackend",
        ("COMPONENTS_READY=" + (@($Ready) -join ",")),
        ("COMPONENTS_FAILED=" + (@($Failed) -join ","))
    )
    # With its own copy of these files STEMwerk does not depend on what Windows has.
    if ($script:vcppStatus -and -not (Test-Path -LiteralPath "$RuntimeBase\.venv\msvcp140.dll")) {
        $lines += "VCPP_RUNTIME_STATUS=$script:vcppStatus"
    }
    [IO.File]::WriteAllText($resultFile, (($lines -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
}

function Stop-Installer([string]$Reason, [string]$Detail) {
    LogLine ("STEMWERK_STATUS detail=" + $Detail) $logFile
    LogLine "STATUS=failed" $logFile
    LogLine ("STATUS_REASON=" + $Reason) $logFile
    Write-InstallerResult "failed" $Reason @() @() ""
    exit 1
}

function Get-InstalledSelection {
    $statePath = Join-NormalizedWindowsPath $stateDir @("components.json")
    if (Test-Path -LiteralPath $statePath) {
        try {
            $data = Get-Content -LiteralPath $statePath -Encoding UTF8 -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            return @($data.selected)
        } catch {
            LogLine "Unreadable component state; keeping the detected installation." $logFile
        }
    }
    # A 2.3.x installation without component state keeps its working Drum Kit runtime.
    $selection = @("normal_stems")
    foreach ($venv in @(".venv-drumsep-directml", ".venv-drumsep-cuda", ".venv-drumsep")) {
        if (Test-Path -LiteralPath (Join-Path $RuntimeBase (Join-Path $venv "Scripts\python.exe"))) {
            $selection += "drum_separation"
            break
        }
    }
    return $selection
}

function Start-QuotedProcess([string]$FileName, [string[]]$Arguments, [string]$OutputFile, [switch]$Optional) {
    $quoted = @($Arguments | ForEach-Object { ConvertTo-WindowsCrtArgument $_ }) -join " "
    # Not Start-Process: it reads [ ] in a redirect path as a wildcard and then starts nothing.
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $FileName
    $info.Arguments = $quoted
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    # A buffer of one byte: the event lines must reach the file while the process runs.
    $share = [IO.FileShare]::ReadWrite
    $streams = @(
        (New-Object IO.FileStream($OutputFile, [IO.FileMode]::Create, [IO.FileAccess]::Write, $share, 1)),
        (New-Object IO.FileStream(($OutputFile + ".err"), [IO.FileMode]::Create, [IO.FileAccess]::Write, $share, 1)))
    try {
        $process = [System.Diagnostics.Process]::Start($info)
    } catch {
        foreach ($stream in $streams) { $stream.Dispose() }
        if ($Optional) { return $null }
        Stop-Installer "process_start_failed" ("Could not start " + $FileName + ": " + $_.Exception.Message)
    }
    $copies = @($process.StandardOutput.BaseStream.CopyToAsync($streams[0]),
        $process.StandardError.BaseStream.CopyToAsync($streams[1]))
    Add-Member -InputObject $process -NotePropertyName OutputCopies -NotePropertyValue $copies
    Add-Member -InputObject $process -NotePropertyName OutputStreams -NotePropertyValue $streams
    return $process
}

# Waits for the process and for the last of its output to reach the files.
function Wait-QuotedProcess($Process) {
    $Process.WaitForExit()
    # A grandchild can keep a pipe open; it does not hold Setup up for ever.
    foreach ($copy in $Process.OutputCopies) { [void]$copy.Wait(5000) }
    foreach ($stream in $Process.OutputStreams) { $stream.Dispose() }
}

function Read-NewLines([string]$Path, [ref]$Offset) {
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    try {
        $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    } catch {
        return @()
    }
    try {
        if ($stream.Length -le $Offset.Value) { return @() }
        [void]$stream.Seek($Offset.Value, [IO.SeekOrigin]::Begin)
        $buffer = New-Object byte[] ($stream.Length - $Offset.Value)
        $read = $stream.Read($buffer, 0, $buffer.Length)
        $end = [Array]::LastIndexOf($buffer, [byte]10, $read - 1)
        if ($end -lt 0) { return @() }
        $Offset.Value += $end + 1
        return @([Text.Encoding]::UTF8.GetString($buffer, 0, $end + 1) -split "`r?`n" | Where-Object { $_ })
    } finally {
        $stream.Dispose()
    }
}

function Get-ComponentLabel([string]$Id) {
    switch ($Id) {
        "normal_stems" { "Stem Split" }
        "drum_separation" { "Kit Split" }
        "vocals_hq" { "Vocals HQ" }
        "vocal_dereverb" { "Vocals De-Reverb" }
        default { $Id }
    }
}

# The install page reads this one file, so its bars and its text cannot disagree.
# The log gets the matching line at the same moment.
$progressFile = Join-NormalizedWindowsPath $logDir @("installer_progress.env")
$script:progress = [ordered]@{ STAGE = 0; PERCENT = 0; STEP_PERCENT = 0; COMPONENT = ""; INDEX = 0; COUNT = 0
    ACTIVITY = ""; DONE_BYTES = [int64]0; TOTAL_BYTES = [int64]0; DETAIL = ""
    CURRENT_FILE = ""; FILE_BYTES = [int64]0; FILE_TOTAL = [int64]0
    PARTS = ""; PART_python = ""; PART_ffmpeg = ""; PART_engine = ""; PART_normal_stems = ""
    PART_drum_separation = ""; PART_vocals_hq = ""; PART_vocal_dereverb = ""; PART_install = ""; PART_gpu = ""
    PART_BYTES = [int64]0 }
$script:fileBytes = @{}
$script:componentBytes = @{}

function Save-SetupProgress {
    $lines = @($script:progress.Keys | ForEach-Object { "$_=$($script:progress[$_])" })
    $temporary = $progressFile + ".tmp"
    [IO.File]::WriteAllText($temporary, (($lines -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $temporary -Destination $progressFile -Force
}

function Get-PartLabel([string]$Id) {
    switch ($Id) {
        "python" { "Python" }
        "ffmpeg" { "FFmpeg" }
        "engine" { "Audio engine" }
        "install" { "Installation" }
        "gpu" { "Graphics card" }
        default { Get-ComponentLabel $Id }
    }
}

# A part is one line below a step on the install page. Every change also goes to the log.
function Set-Part([string]$Id, [string]$State) {
    $key = "PART_" + $Id
    if ($script:progress[$key] -eq $State) { return }
    $script:progress[$key] = $State
    if ($State -notin "waiting", "none") {
        LogLine ("[{0}/4] {1}: {2}" -f $script:progress.STAGE, (Get-PartLabel $Id), $State) $logFile
    }
    Save-SetupProgress
}

# Python and FFmpeg are "checking" until there is something to fetch or unpack.
function Update-ToolPart([string]$Detail) {
    if ([int]$script:progress.STAGE -ne 2) { return }
    $id = if ($script:progress.PART_ffmpeg) { "ffmpeg" } else { "python" }
    if ($Detail -match "^(Installing|Extracting|Downloading) ") { Set-Part $id "installing" }
}

function Enter-SetupStage([int]$Stage, [string]$Title, [int]$Percent) {
    LogLine ("[$Stage/4] " + $Title) $logFile
    $script:progress.STAGE = $Stage
    $script:progress.PERCENT = [Math]::Max([int]$script:progress.PERCENT, $Percent)
    $script:progress.STEP_PERCENT = 0
    foreach ($key in "COMPONENT", "ACTIVITY", "DETAIL") { $script:progress[$key] = "" }
    Save-SetupProgress
}

function Set-CurrentFile([string]$Name, [int64]$Bytes, [int64]$Total) {
    $script:progress.CURRENT_FILE = $Name
    $script:progress.FILE_BYTES = $Bytes
    $script:progress.FILE_TOTAL = $Total
}

# The file the bootstrap is downloading now, or nothing.
function Update-FromDownload {
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $downloadStatus -Encoding UTF8 -ErrorAction SilentlyContinue) {
        $pair = $line -split '=', 2
        if ($pair.Count -eq 2) { $values[$pair[0]] = $pair[1] }
    }
    if ($values.FILE) {
        $script:downloadShown = $true
        Set-CurrentFile $values.FILE ([int64]$values.BYTES) ([Math]::Max([int64]0, [int64]$values.TOTAL))
        if ([int]$script:progress.STAGE -eq 2) {
            Update-ToolPart "Downloading "
            # Python covers 3 to 9 percent of the installation, FFmpeg 9 to 15.
            if ([int64]$values.TOTAL -gt 0) {
                $from = if ($script:progress.PART_ffmpeg) { 9 } else { 3 }
                $share = [Math]::Min(1.0, [double]$values.BYTES / [double]$values.TOTAL)
                $script:progress.PERCENT = [Math]::Max([int]$script:progress.PERCENT, [int][Math]::Floor($from + 6 * $share))
            }
        }
        Save-SetupProgress
    } elseif ($script:downloadShown) {
        $script:downloadShown = $false
        Set-CurrentFile "" 0 0
        Save-SetupProgress
    }
}

# Share is how far the current component is; each component is one equal part.
function Set-ComponentShare([double]$Share) {
    if ([int]$script:progress.COUNT -lt 1) { return }
    $done = ([int]$script:progress.INDEX - 1 + $Share) / [int]$script:progress.COUNT
    $script:progress.STEP_PERCENT = [Math]::Max([int]$script:progress.STEP_PERCENT, [int][Math]::Floor(100 * $done))
    $script:progress.PERCENT = [Math]::Max([int]$script:progress.PERCENT, [int][Math]::Floor(15 + 77 * $done))
}

# The parts that follow from what the current component is doing.
function Update-ComponentParts([string]$Activity) {
    $id = [string]$script:progress.COMPONENT
    if (-not $id) { return }
    # The audio engine is the runtime that Stem Split installs; the others add their own.
    if ($Activity -eq "runtime" -and $id -eq "normal_stems") {
        Set-Part "engine" "installing"
        Set-Part $id "waiting"
        return
    }
    if ($script:progress.PART_engine -eq "installing") { Set-Part "engine" "ready" }
    $state = switch ($Activity) {
        "check" { "checking" }
        "download" { "installing" }
        "import" { "installing" }
        "runtime" { "installing" }
        "verify" { "testing" }
        "ready" { "ready" }
    }
    if ($state) { Set-Part $id $state }
}

function Set-ComponentActivity([string]$Activity, [string]$Words, [double]$Share) {
    Update-ComponentParts $Activity
    if ($script:progress.ACTIVITY -ne $Activity) {
        $script:progress.ACTIVITY = $Activity
        $script:progress.DETAIL = ""
        # A step can be reported before any component has started: there is no name to log it under.
        if ($script:progress.COMPONENT) {
            LogLine ("  {0} ({1} of {2}): {3}" -f (Get-ComponentLabel $script:progress.COMPONENT),
                $script:progress.INDEX, $script:progress.COUNT, $Words) $logFile
        }
    }
    Set-ComponentShare $Share
    Save-SetupProgress
}

function Write-ProgressEvent($Event) {
    if ($Event.event -eq "component_start") {
        $script:progress.COMPONENT = [string]$Event.component
        $script:progress.INDEX = [int]$Event.index
        $script:progress.COUNT = [int]$Event.count
        $script:progress.ACTIVITY = ""
        $script:componentBytes = @{}
        $script:progress.PART_BYTES = [int64]0
        Set-ComponentActivity "check" "checking" 0
    } elseif ($Event.event -eq "stage") {
        switch ($Event.stage) {
            "hardware_detect" { LogLine "STEMWERK_STATUS detail=Detecting graphics adapters." $logFile }
            "model_download" { Set-ComponentActivity "download" "downloading model files" 0.1 }
            "model_import" { Set-ComponentActivity "import" "copying model files from your folder" 0.3 }
            "runtime_install" { Set-ComponentActivity "runtime" "installing the software" 0.65 }
            "verify" { Set-ComponentActivity "verify" "verifying" 0.85 }
            "finalize" { Enter-SetupStage 4 "Finishing up" 92 }
        }
    } elseif ($Event.event -eq "progress") {
        # A file that two components share is downloaded, and counted, once.
        $script:fileBytes[[string]$Event.file] = [int64]$Event.bytes
        $sum = [int64]0
        foreach ($value in $script:fileBytes.Values) { $sum += $value }
        $script:progress.DONE_BYTES = $sum
        $script:componentBytes[[string]$Event.file] = [int64]$Event.bytes
        $own = [int64]0
        foreach ($value in $script:componentBytes.Values) { $own += $value }
        $script:progress.PART_BYTES = $own
        Set-CurrentFile ([string]$Event.file) ([int64]$Event.bytes) ([int64]$Event.total)
        $total = [int64]$script:progress.TOTAL_BYTES
        if ($total -gt 0) { Set-ComponentShare (0.1 + 0.5 * [Math]::Min(1.0, $sum / $total)) }
        Save-SetupProgress
    } elseif ($Event.event -eq "download_failed") {
        LogLine ("Download failed for " + $Event.model + " (" + $Event.reason + "): " + $Event.detail) $logFile
    } elseif ($Event.event -eq "component_ready") {
        Set-ComponentActivity "ready" "ready" 1.0
    }
}

# Status lines the bootstrap writes to its own log, shown under the current step.
function Update-FromComponentLog {
    $changed = $false
    foreach ($line in (Read-NewLines $componentLog ([ref]$script:componentOffset))) {
        if ($line -like "STEMWERK_STATUS detail=*") {
            LogLine $line $logFile
            $script:progress.DETAIL = $line.Substring("STEMWERK_STATUS detail=".Length)
            Update-ToolPart $script:progress.DETAIL
            $changed = $true
        }
    }
    if ($changed) { Save-SetupProgress }
}

function Wait-SetupProcess($Process) {
    while (-not $Process.HasExited) {
        Update-FromComponentLog
        Update-FromDownload
        Start-Sleep -Milliseconds 250
    }
    Wait-QuotedProcess $Process
    Update-FromComponentLog
    Update-FromDownload
}

# The wizard writes this file when the person confirms Cancel. Setup stops
# between steps and during downloads, never in the middle of a package install.
function Test-CancelRequested { return (Test-Path -LiteralPath $cancelFile) }

function Stop-Cancelled([string[]]$Ready, [string]$EffectiveBackend) {
    $remaining = @($selection | Where-Object { $installedBefore -notcontains $_ -and $Ready -notcontains $_ } |
        ForEach-Object { $_ + ":cancelled" })
    LogLine "STEMWERK_STATUS detail=Setup stopped at your request." $logFile
    LogLine "Setup stopped at your request. Installed components are unchanged." $logFile
    LogLine "STATUS=cancelled" $logFile
    Write-InstallerResult "cancelled" "cancelled" $Ready $remaining $EffectiveBackend
    Remove-Item -LiteralPath $cancelFile -Force -ErrorAction SilentlyContinue
    exit 1
}

# The first processing on a graphics card compares one block with the processor, which takes a while.
# Doing that here means it need not. Never a reason to fail the installation: whatever does not finish
# is simply done by the first processing.
function Invoke-GraphicsCheck([string]$Worker, [string[]]$Workflows, [int]$TimeoutSeconds) {
    # The runtime's own Python: it has the packages processing uses. The base interpreter that runs
    # Component Setup does not, and would find no card to check.
    $python = Join-NormalizedWindowsPath $RuntimeBase @(".venv", "Scripts", "python.exe")
    if (-not (Test-Path -LiteralPath $python)) {
        LogLine ("Graphics card check could not run: " + $python + " is missing; the first processing in REAPER does it.") $logFile
        return
    }
    $script:progress.ACTIVITY = "gpu_check"
    foreach ($key in "COMPONENT", "DETAIL") { $script:progress[$key] = "" }
    $script:progress.PERCENT = [Math]::Max([int]$script:progress.PERCENT, 94)
    Set-Part "gpu" "testing"
    Save-SetupProgress
    LogLine "STEMWERK_STATUS detail=Checking the graphics card with the processor." $logFile
    $env:STEMWERK_RUNTIME_BASE = $RuntimeBase
    $env:AUDIO_SEPARATOR_MODEL_DIR = $ModelDir
    $events = Join-Path $logDir "graphics_check.jsonl"
    $outcome = "did not pass"
    $results = @{}
    try {
        $process = Start-QuotedProcess $python @("-I", "-B", $Worker, "--directml-selfcheck", ($Workflows -join ",")) $events -Optional
        if ($process) {
            $timer = [Diagnostics.Stopwatch]::StartNew()
            $offset = 0
            while ($true) {
                $finished = $process.HasExited
                if (-not $finished) {
                    if (Test-CancelRequested) { $outcome = "skipped at your request" }
                    elseif ($timer.Elapsed.TotalSeconds -ge $TimeoutSeconds) { $outcome = "stopped after $TimeoutSeconds seconds" }
                    if ($outcome -ne "did not pass") {
                        try { $process.Kill() } catch {}
                        break
                    }
                }
                # The results are the last lines: wait for them to reach the file.
                if ($finished) { Wait-QuotedProcess $process }
                foreach ($line in (Read-NewLines $events ([ref]$offset))) {
                    if ($line -notlike '{*') { continue }
                    try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
                    if ($parsed.event -eq "graphics_check_result") { $results[[string]$parsed.component] = [string]$parsed.outcome }
                    if ($parsed.event -ne "graphics_check") { continue }
                    $script:progress.COMPONENT = [string]$parsed.component
                    $script:progress.INDEX = [int]$parsed.index
                    $script:progress.COUNT = [int]$parsed.count
                    Save-SetupProgress
                }
                if ($finished) { break }
                Start-Sleep -Milliseconds 500
            }
            Wait-QuotedProcess $process
            if ($outcome -eq "did not pass" -and $process.ExitCode -eq 0) { $outcome = "finished" }
        }
    } catch {
        LogLine ("Graphics card check: " + $_.Exception.Message) $logFile
    }
    Remove-Item Env:STEMWERK_RUNTIME_BASE, Env:AUDIO_SEPARATOR_MODEL_DIR -ErrorAction SilentlyContinue
    if ($outcome -ne "finished") {
        LogLine ("Graphics card check " + $outcome + "; the first processing in REAPER does it.") $logFile
        return
    }
    # Exit code 0 only says that nothing failed; the worker says what it did for each component.
    $passed = $true
    foreach ($id in $Workflows) {
        $words = switch ([string]$results[$id]) {
            "checked" { "checked now" }
            "still_valid" { "still valid from earlier" }
            "no_card" { "no suitable graphics card" }
            "not_remembered" { "could not be remembered" }
            default { "no result reported" }
        }
        if (@("checked", "still_valid") -notcontains $results[$id]) { $passed = $false }
        LogLine ("Graphics card check, {0}: {1}." -f (Get-ComponentLabel $id), $words) $logFile
    }
    if ($passed) {
        LogLine "Graphics card check passed." $logFile
    } else {
        LogLine "Graphics card check not confirmed; a card that still needs it is checked by the first processing in REAPER." $logFile
    }
}

function Get-StateValue([string]$Path, [string]$Key) {
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8 -ErrorAction SilentlyContinue) {
        if ($line.StartsWith($Key + "=")) { return $line.Substring($Key.Length + 1).Trim() }
    }
    return ""
}

# True only when Component Setup itself has no operation left and every chosen
# component is ready. Anything missing or unexpected means "not proven".
function Test-NothingToChange($Plan, [string[]]$Selection) {
    if (-not $Plan -or $Plan.ok -ne $true -or $Plan.verify_only -ne $false) { return $false }
    $operations = $Plan.operations
    if ($null -eq $operations -or $null -eq $operations.runtime -or $null -eq $operations.models) { return $false }
    if (@($operations.runtime.PSObject.Properties).Count -ne 0) { return $false }
    if (@($operations.models.PSObject.Properties).Count -ne 0) { return $false }
    if (@($operations.remove_components).Count -ne 0 -or @($operations.remove_assets).Count -ne 0) { return $false }
    $installed = @($Plan.state.selected | Sort-Object) -join ","
    if ($installed -ne (@($Selection | Sort-Object) -join ",")) { return $false }
    $backend = [string]$Plan.effective_backend
    if (-not $backend) { return $false }
    foreach ($id in $Selection) {
        # A component can be verified on another backend (Plus on the CPU when no GPU qualifies).
        $row = $Plan.readiness.$id
        $target = $backend
        if ($row.backend_map -and $row.backend_map.$backend) { $target = [string]$row.backend_map.$backend }
        if ([string]$row.$target -ne "ready") { return $false }
    }
    return $true
}

# Component Setup plans a pure verification when only DrumSep evidence is missing
# or stale; applying that plan needs the same flag or it no longer matches.
function Get-VerifyOnlyArguments($Plan) {
    if ($Plan.verify_only -eq $true) { return "--verify-only" }
}

# A verification that failed, or a plan that no longer matched, is planned once
# more: the second plan then contains the repair.
function Test-PlanAgain([int]$Attempt, $Plan, $Result) {
    if ($Attempt -ne 1 -or -not $Result -or $Result.ok -or [string]$Result.reason -eq "cancelled") { return $false }
    return ($Plan.verify_only -eq $true -or [string]$Result.reason -eq "replan_required")
}

$env:STEMWERK_INSTALLER = "1"
if ($BundledRuntime.IsPresent) {
    $env:STEMWERK_BUNDLED_RUNTIME = "1"
} else {
    Remove-Item Env:STEMWERK_BUNDLED_RUNTIME -ErrorAction SilentlyContinue
}
if ($OfflineBundledAllmodels.IsPresent) {
    $env:STEMWERK_OFFLINE_BUNDLED_ALLMODELS = "1"
}
# Setup provisions; only processing workers are barred from downloading.
Remove-Item Env:STEMWERK_PROCESSING_MAY_DOWNLOAD -ErrorAction SilentlyContinue
Remove-Item Env:AUDIO_SEPARATOR_MODEL_DIR, Env:PYTHONHOME, Env:PYTHONPATH -ErrorAction SilentlyContinue

if ($PlanOnly) {
    # 10 = a normal run is needed, or it cannot be shown that it is not.
    $selection = @($Components -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $python = Join-NormalizedWindowsPath $RuntimeBase @(".venv", "Scripts", "python.exe")
    if ($selection.Count -eq 0 -or -not $ModelDir -or -not $PlanOutput) { exit 10 }
    if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $setupScript)) { exit 10 }
    if ((Get-StateValue $resultFile "STATUS") -ne "ok") { exit 10 }
    foreach ($key in "FFMPEG_PATH", "FFPROBE_PATH") {
        $tool = Get-StateValue $stateFile $key
        if (-not $tool -or -not (Test-Path -LiteralPath $tool)) { exit 10 }
    }
    $arguments = @("-I", "-B", $setupScript, "plan", "--base", $RuntimeBase,
        "--models", (Normalize-WindowsPath $ModelDir), "--selected", ($selection -join ","), "--backend", $Backend)
    if (-not [string]::IsNullOrWhiteSpace($ImportDir)) { $arguments += @("--local-source", $ImportDir) }
    $process = Start-QuotedProcess $python $arguments $PlanOutput
    Wait-QuotedProcess $process
    $plan = $null
    foreach ($line in Get-Content -LiteralPath $PlanOutput -Encoding UTF8 -ErrorAction SilentlyContinue) {
        try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
        if ($parsed.event -eq "result") { $plan = $parsed }
    }
    if ($process.ExitCode -eq 0 -and (Test-NothingToChange $plan $selection)) { exit 0 }
    exit 10
}

if (Test-Path -LiteralPath $resultFile) { Remove-Item -LiteralPath $resultFile -Force }
LogLine "Installer bootstrap started" $logFile
LogLine ("RUNTIME_BASE=" + $RuntimeBase) $logFile
LogLine ("Installer progress log: " + $logFile) $logFile
if ($cleanRuntimeRequested) {
    LogLine "STEMWERK_STATUS detail=Applying requested pre-setup cleanup." $logFile
    LogLine "STEMWERK_STATUS detail=Removed previous runtime state/logs/venv/cache folders." $logFile
} else {
    LogLine "STEMWERK_STATUS detail=Keeping existing runtime cache and model folders." $logFile
}

if (-not (Test-Path -LiteralPath $bootstrap)) { Stop-Installer "missing_bootstrap" "The bootstrap script is missing." }
if (-not (Test-Path -LiteralPath $setupScript)) { Stop-Installer "missing_component_setup" "The component setup is missing." }

# The model folder is remembered so REAPER and processing use the same one.
$defaultModels = Join-NormalizedWindowsPath $RuntimeBase @('models')
$modelDirFile = Join-NormalizedWindowsPath $stateDir @("model_dir.txt")
if ([string]::IsNullOrWhiteSpace($ModelDir) -and (Test-Path -LiteralPath $modelDirFile)) {
    $ModelDir = (Get-Content -LiteralPath $modelDirFile -Raw -Encoding UTF8).Trim()
}
if ([string]::IsNullOrWhiteSpace($ModelDir)) { $ModelDir = $defaultModels }
$ModelDir = Normalize-WindowsPath $ModelDir
if (-not [IO.Path]::IsPathRooted($ModelDir)) { Stop-Installer "unsafe_setup_path" "The model folder must be a full path." }
$rememberModelDir = {
    if ($ModelDir -ieq (Normalize-WindowsPath $defaultModels)) {
        if (Test-Path -LiteralPath $modelDirFile) { Remove-Item -LiteralPath $modelDirFile -Force }
    } else {
        [IO.File]::WriteAllText($modelDirFile, $ModelDir, (New-Object System.Text.UTF8Encoding($false)))
    }
}
# REAPER reads this file at once. An existing installation keeps its working folder until
# the new one holds a component; a first installation records the choice right away.
$hasSetup = Test-Path -LiteralPath (Join-NormalizedWindowsPath $stateDir @("components.json"))
if (-not $hasSetup) { & $rememberModelDir }

$selection = @($Components -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($selection.Count -eq 0) { $selection = @(Get-InstalledSelection) }
if ($selection -notcontains "normal_stems") { $selection = @("normal_stems") + $selection }

$cancelFile = Join-NormalizedWindowsPath $stateDir @("installer_cancel.flag")
$env:STEMWERK_CANCEL_FILE = $cancelFile
$downloadStatus = Join-NormalizedWindowsPath $logDir @("download_status.env")
Remove-Item -LiteralPath $downloadStatus -Force -ErrorAction SilentlyContinue
$env:STEMWERK_DOWNLOAD_STATUS = $downloadStatus
$installedBefore = @()
if ((Test-Path -LiteralPath (Join-NormalizedWindowsPath $stateDir @("components.json"))) -or
    (Test-Path -LiteralPath (Join-NormalizedWindowsPath $RuntimeBase @(".venv", "Scripts", "python.exe")))) {
    $installedBefore = @(Get-InstalledSelection)
}
$script:componentOffset = if (Test-Path -LiteralPath $componentLog) { (Get-Item -LiteralPath $componentLog).Length } else { 0 }

$script:progress.PARTS = @("normal_stems", "drum_separation", "vocals_hq", "vocal_dereverb" |
    Where-Object { $selection -contains $_ }) -join ","
Enter-SetupStage 1 "Preparing" 1
if (Test-CancelRequested) { Stop-Cancelled @() "" }
Enter-SetupStage 2 "Python and FFmpeg" 3
Set-Part "python" "checking"
$pythonOutput = Join-NormalizedWindowsPath $logDir @("ensure_python.txt")
$process = Start-QuotedProcess "powershell.exe" @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $bootstrap,
    "-RuntimeBase", $RuntimeBase, "-StateFile", (Join-NormalizedWindowsPath $stateDir @("python.env")),
    "-LogFile", $componentLog, "-Mode", "ensure-python") $pythonOutput
Wait-SetupProcess $process
if (Test-CancelRequested) { Stop-Cancelled @() "" }
$python = ""
foreach ($line in Get-Content -LiteralPath $pythonOutput -Encoding UTF8 -ErrorAction SilentlyContinue) {
    if ($line -like "STEMWERK_VERDICT=*") { $python = $line.Substring("STEMWERK_VERDICT=".Length) }
    if ($line -like "STEMWERK_VCPP=*") { $script:vcppStatus = $line.Substring("STEMWERK_VCPP=".Length) }
}
if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $python)) {
    Set-Part "python" "failed"
    Stop-Installer "python_missing" "Python 3.11 or 3.12 could not be prepared."
}
Set-Part "python" "ready"
Set-Part "ffmpeg" "checking"
$process = Start-QuotedProcess "powershell.exe" @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $bootstrap,
    "-RuntimeBase", $RuntimeBase, "-StateFile", (Join-NormalizedWindowsPath $stateDir @("ffmpeg.env")),
    "-LogFile", $componentLog, "-Mode", "ensure-ffmpeg") (Join-NormalizedWindowsPath $logDir @("ensure_ffmpeg.txt"))
Wait-SetupProcess $process
# Not fatal here: the component install prepares FFmpeg again and reports it.
if ($process.ExitCode -ne 0) { LogLine "FFmpeg is not ready yet; the component install tries again." $logFile }
else { Set-Part "ffmpeg" "ready" }
if (Test-CancelRequested) { Stop-Cancelled @() "" }

Enter-SetupStage 3 "Components" 15
$common = @("-I", "-B", $setupScript)
$options = @("--base", $RuntimeBase, "--models", $ModelDir, "--selected", ($selection -join ","), "--backend", $Backend)
if (-not [string]::IsNullOrWhiteSpace($ImportDir)) { $options += @("--local-source", $ImportDir) }
foreach ($attempt in 1, 2) {
    $process = Start-QuotedProcess $python ($common + @("plan") + $options) $eventFile
    Wait-QuotedProcess $process
    $plan = $null
    foreach ($line in Get-Content -LiteralPath $eventFile -Encoding UTF8 -ErrorAction SilentlyContinue) {
        try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
        if ($parsed.event -eq "result") { $plan = $parsed }
    }
    if (-not $plan -or -not $plan.ok) {
        $reason = if ($plan) { [string]$plan.reason } else { "plan_failed" }
        Stop-Installer $reason ("The installation could not be planned: " + $reason)
    }
    if ([string]$plan.plan_id -notmatch '^[0-9a-f]{64}$') { Stop-Installer "plan_failed" "The installation plan has no identity." }
    $effectiveBackend = [string]$plan.effective_backend
    # The graphics card line is left out when there is nothing to test.
    $script:progress.PART_gpu = if ($effectiveBackend -eq "directml" -and
        @($selection | Where-Object { $_ -in "vocals_hq", "vocal_dereverb" }).Count -gt 0) { "waiting" } else { "none" }
    LogLine ("STEMWERK_STATUS detail=Selected processing backend: " + $effectiveBackend) $logFile
    if (Test-CancelRequested) { Stop-Cancelled @() $effectiveBackend }
    $script:fileBytes = @{}
    $script:progress.TOTAL_BYTES = [int64]$plan.storage_estimate.model_download_bytes
    $script:progress.DONE_BYTES = [int64]0

    $process = Start-QuotedProcess $python ($common + @("apply") + $options + @(
        "--consent", "--plan-id", [string]$plan.plan_id, "--progress-events") + @(Get-VerifyOnlyArguments $plan)) $eventFile
    $eventOffset = 0
    $result = $null
    $ready = @()
    while ($true) {
        $finished = $process.HasExited
        if ($finished) { Wait-QuotedProcess $process }
        foreach ($line in (Read-NewLines $eventFile ([ref]$eventOffset))) {
            try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
            if ($parsed.event -eq "result") { $result = $parsed } else { Write-ProgressEvent $parsed }
            if ($parsed.event -eq "component_ready") { $ready += [string]$parsed.component }
        }
        Update-FromComponentLog
        Update-FromDownload
        if ($finished) { break }
        Start-Sleep -Milliseconds 500
    }
    if (Test-PlanAgain $attempt $plan $result) { continue }
    break
}

if (-not $result) {
    Stop-Installer "setup_interrupted" "Component setup stopped before reporting a result."
}
if ([string]$result.reason -eq "cancelled") { Stop-Cancelled $ready $effectiveBackend }
if ($hasSetup -and ($result.ok -or $ready -contains "normal_stems")) { & $rememberModelDir }
$failed = @()
if ($result.errors) {
    foreach ($entry in $result.errors.PSObject.Properties) { $failed += ($entry.Name + ":" + [string]$entry.Value) }
}
if ([int]$script:progress.STAGE -lt 4) { Enter-SetupStage 4 "Finishing up" 92 }
foreach ($entry in $failed) { Set-Part (($entry -split ":", 2)[0]) "failed" }
if ($script:progress.PART_engine -eq "installing") { Set-Part "engine" "ready" }
Set-Part "install" "checking"
LogLine "STEMWERK_STATUS detail=Calculating installed size..." $logFile
$process = Start-QuotedProcess "powershell.exe" @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $bootstrap,
    "-RuntimeBase", $RuntimeBase, "-StateFile", $stateFile,
    "-LogFile", $componentLog, "-Mode", "measure-footprint") (Join-NormalizedWindowsPath $logDir @("footprint.txt"))
Wait-SetupProcess $process
Set-Part "install" "ready"

$plusChosen = @("vocals_hq", "vocal_dereverb" | Where-Object {
    $selection -contains $_ -and ($result.ok -or $ready -contains $_) })
if ($effectiveBackend -eq "directml" -and $plusChosen.Count -gt 0 -and -not (Test-CancelRequested)) {
    Invoke-GraphicsCheck (Join-NormalizedWindowsPath $scriptRoot @("audio_separator_process.py")) $plusChosen 300
    Set-Part "gpu" "ready"
}
Remove-Item -LiteralPath $cancelFile -Force -ErrorAction SilentlyContinue

if ($result.ok) {
    LogLine "Bootstrap complete" $logFile
    Write-InstallerResult "ok" "" $ready @() $effectiveBackend
    exit 0
}
$reason = if ($failed.Count -gt 0) { "component_failed" } else { [string]$result.reason }
foreach ($entry in $failed) { LogLine ("STEMWERK_STATUS detail=Failed: " + $entry) $logFile }
LogLine "STATUS=failed" $logFile
LogLine ("STATUS_REASON=" + $reason) $logFile
Write-InstallerResult "failed" $reason $ready $failed $effectiveBackend
exit 1
