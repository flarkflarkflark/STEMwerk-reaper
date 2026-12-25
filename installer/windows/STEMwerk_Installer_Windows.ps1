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
        Add-Content -Path $Path -Value $Message -Encoding ascii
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
    if (-not (Test-Path $target)) { return $false }
    Remove-TreeWithoutFollowingLinks $target
    return (-not (Test-Path $target))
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
    $runtimeTargets = @("state", "logs", ".venv", ".venv-gpu", "cache", "tmp", "temp", "bin", "ffmpeg", "python")
    foreach ($target in $runtimeTargets) {
        Remove-ChildDirectory -BasePath $RuntimeBase -ChildName $target | Out-Null
    }
}

if (-not $PlanOnly) {
    New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null

    # Clear previous run artifacts so UI log shows the current run only. The
    # bootstrap state stays: it records the installed backend and FFmpeg path.
    if (Test-Path $logFile) { Remove-Item $logFile -Force -ErrorAction SilentlyContinue }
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
    if ($script:vcppStatus) { $lines += "VCPP_RUNTIME_STATUS=$script:vcppStatus" }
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
            $data = Get-Content -LiteralPath $statePath -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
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

function Start-QuotedProcess([string]$FileName, [string[]]$Arguments, [string]$OutputFile) {
    $quoted = @($Arguments | ForEach-Object { ConvertTo-WindowsCrtArgument $_ }) -join " "
    $process = Start-Process -FilePath $FileName -ArgumentList $quoted -NoNewWindow -PassThru `
        -RedirectStandardOutput $OutputFile -RedirectStandardError ($OutputFile + ".err")
    # Reading the handle keeps ExitCode available after the process ends.
    $null = $process.Handle
    return $process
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
        "normal_stems" { "Normal Stem Separation" }
        "drum_separation" { "Drum Separation" }
        "vocals_hq" { "Vocals HQ" }
        "vocal_dereverb" { "Vocal De-Reverb" }
        default { $Id }
    }
}

function Write-ProgressEvent($Event) {
    $label = if ($Event.component) { Get-ComponentLabel $Event.component } else { "" }
    if ($Event.event -eq "stage") {
        switch ($Event.stage) {
            "hardware_detect" { LogLine "STEMWERK_STATUS detail=Detecting graphics adapters." $logFile }
            "model_download" { LogLine ("STEMWERK_STATUS detail=Downloading models: " + $label) $logFile }
            "model_import" { LogLine ("STEMWERK_STATUS detail=Importing local models: " + $label) $logFile }
            "runtime_install" { LogLine ("STEMWERK_STATUS detail=Installing runtime: " + $label) $logFile }
            "verify" { LogLine ("STEMWERK_STATUS detail=Verifying: " + $label) $logFile }
            "finalize" { LogLine "[5/5] Verifying the installation" $logFile }
        }
    } elseif ($Event.event -eq "component_ready") {
        LogLine ("STEMWERK_STATUS detail=Ready: " + $label) $logFile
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
    if ($Attempt -ne 1 -or -not $Result -or $Result.ok) { return $false }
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
    $process.WaitForExit()
    $plan = $null
    foreach ($line in Get-Content -LiteralPath $PlanOutput -ErrorAction SilentlyContinue) {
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
if ($ModelDir -ieq (Normalize-WindowsPath $defaultModels)) {
    if (Test-Path -LiteralPath $modelDirFile) { Remove-Item -LiteralPath $modelDirFile -Force }
} else {
    [IO.File]::WriteAllText($modelDirFile, $ModelDir, (New-Object System.Text.UTF8Encoding($false)))
}

$selection = @($Components -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($selection.Count -eq 0) { $selection = @(Get-InstalledSelection) }
if ($selection -notcontains "normal_stems") { $selection = @("normal_stems") + $selection }

LogLine "[1/5] Preparing runtime folders" $logFile
LogLine "[2/5] Preparing Python" $logFile
$pythonOutput = Join-NormalizedWindowsPath $logDir @("ensure_python.txt")
$process = Start-QuotedProcess "powershell.exe" @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $bootstrap,
    "-RuntimeBase", $RuntimeBase, "-StateFile", (Join-NormalizedWindowsPath $stateDir @("python.env")),
    "-LogFile", $componentLog, "-Mode", "ensure-python") $pythonOutput
$process.WaitForExit()
$python = ""
foreach ($line in Get-Content -LiteralPath $pythonOutput -ErrorAction SilentlyContinue) {
    if ($line -like "STEMWERK_VERDICT=*") { $python = $line.Substring("STEMWERK_VERDICT=".Length) }
    if ($line -like "STEMWERK_VCPP=*") { $script:vcppStatus = $line.Substring("STEMWERK_VCPP=".Length) }
}
if ($process.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $python)) {
    Stop-Installer "python_missing" "Python 3.11 or 3.12 could not be prepared."
}

LogLine "[3/5] Checking the installation" $logFile
$common = @("-I", "-B", $setupScript)
$options = @("--base", $RuntimeBase, "--models", $ModelDir, "--selected", ($selection -join ","), "--backend", $Backend)
if (-not [string]::IsNullOrWhiteSpace($ImportDir)) { $options += @("--local-source", $ImportDir) }
foreach ($attempt in 1, 2) {
    $process = Start-QuotedProcess $python ($common + @("plan") + $options) $eventFile
    $process.WaitForExit()
    $plan = $null
    foreach ($line in Get-Content -LiteralPath $eventFile -ErrorAction SilentlyContinue) {
        try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
        if ($parsed.event -eq "result") { $plan = $parsed }
    }
    if (-not $plan -or -not $plan.ok) {
        $reason = if ($plan) { [string]$plan.reason } else { "plan_failed" }
        Stop-Installer $reason ("The installation could not be planned: " + $reason)
    }
    if ([string]$plan.plan_id -notmatch '^[0-9a-f]{64}$') { Stop-Installer "plan_failed" "The installation plan has no identity." }
    $effectiveBackend = [string]$plan.effective_backend
    LogLine ("STEMWERK_STATUS detail=Selected processing backend: " + $effectiveBackend) $logFile

    LogLine "[4/5] Installing and verifying components" $logFile
    $process = Start-QuotedProcess $python ($common + @("apply") + $options + @(
        "--consent", "--plan-id", [string]$plan.plan_id, "--progress-events") + @(Get-VerifyOnlyArguments $plan)) $eventFile
    $eventOffset = 0
    $logOffset = if (Test-Path -LiteralPath $componentLog) { (Get-Item -LiteralPath $componentLog).Length } else { 0 }
    $result = $null
    $ready = @()
    while ($true) {
        $finished = $process.HasExited
        foreach ($line in (Read-NewLines $eventFile ([ref]$eventOffset))) {
            try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
            if ($parsed.event -eq "result") { $result = $parsed } else { Write-ProgressEvent $parsed }
            if ($parsed.event -eq "component_ready") { $ready += [string]$parsed.component }
        }
        foreach ($line in (Read-NewLines $componentLog ([ref]$logOffset))) {
            if ($line -like "STEMWERK_STATUS detail=*") { LogLine $line $logFile }
        }
        if ($finished) { break }
        Start-Sleep -Milliseconds 500
    }
    if (Test-PlanAgain $attempt $plan $result) { continue }
    break
}

if (-not $result) {
    Stop-Installer "setup_interrupted" "Component setup stopped before reporting a result."
}
$failed = @()
if ($result.errors) {
    foreach ($entry in $result.errors.PSObject.Properties) { $failed += ($entry.Name + ":" + [string]$entry.Value) }
}
LogLine "STEMWERK_STATUS detail=Calculating installed size..." $logFile
$process = Start-QuotedProcess "powershell.exe" @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $bootstrap,
    "-RuntimeBase", $RuntimeBase, "-StateFile", $stateFile,
    "-LogFile", $componentLog, "-Mode", "measure-footprint") (Join-NormalizedWindowsPath $logDir @("footprint.txt"))
$process.WaitForExit()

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
