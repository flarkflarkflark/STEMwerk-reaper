# Preview build only: plays a recorded installer_progress.env sequence in place
# of the installation. "=== name" starts a frame, "log: text" adds a log line,
# KEY=VALUE changes a progress field; fields keep their value in later frames.
param(
    [Parameter(Mandatory = $true)][string]$Frames,
    [Parameter(Mandatory = $true)][string]$RuntimeBase,
    [string]$Hold = "",
    [ValidateSet("ok", "failed", "cancelled")][string]$Outcome = "ok",
    [int]$FrameMilliseconds = 600
)

$ErrorActionPreference = "Stop"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$logs = Join-Path $RuntimeBase "logs"
$state = Join-Path $RuntimeBase "state"
[void][IO.Directory]::CreateDirectory($logs)
[void][IO.Directory]::CreateDirectory($state)
$progressFile = Join-Path $logs "installer_progress.env"
$logFile = Join-Path $logs "bootstrap.log"
$marker = Join-Path $RuntimeBase "preview.frame"
$stop = Join-Path $RuntimeBase "preview.stop"
[IO.File]::WriteAllText($logFile, "", $utf8)

function Write-Atomic([string]$Path, [string]$Text) {
    $temp = $Path + ".tmp"
    [IO.File]::WriteAllText($temp, $Text, $utf8)
    # The page reads the file while it is written; try again when it is in use.
    for ($i = 0; $i -lt 20; $i++) {
        try { Move-Item -LiteralPath $temp -Destination $Path -Force; return } catch { Start-Sleep -Milliseconds 25 }
    }
}

function Add-LogLine([string]$Text) {
    # The page reads the log while it is written; try again when it is in use.
    for ($i = 0; $i -lt 20; $i++) {
        try { [IO.File]::AppendAllText($logFile, $Text + "`r`n", $utf8); return } catch { Start-Sleep -Milliseconds 25 }
    }
}

$progress = [ordered]@{}
$name = ""
$lines = New-Object System.Collections.Generic.List[string]
$blocks = New-Object System.Collections.Generic.List[object]
foreach ($line in [IO.File]::ReadAllLines($Frames, $utf8)) {
    if ($line -match "^=== (\S+)") {
        if ($name) { $blocks.Add(@($name, $lines.ToArray())) }
        $name = $Matches[1]
        $lines.Clear()
    } elseif ($name -and $line -and -not $line.StartsWith("#")) {
        $lines.Add($line)
    }
}
if ($name) { $blocks.Add(@($name, $lines.ToArray())) }

foreach ($block in $blocks) {
    if (Test-Path -LiteralPath (Join-Path $state "installer_cancel.flag")) { $Outcome = "cancelled"; break }
    foreach ($line in $block[1]) {
        if ($line.StartsWith("log: ")) {
            Add-LogLine $line.Substring(5)
        } else {
            $key, $value = $line -split "=", 2
            $progress[$key] = $value
        }
    }
    Write-Atomic $progressFile ((@($progress.Keys | ForEach-Object { "$_=$($progress[$_])" }) -join "`r`n") + "`r`n")
    Write-Atomic $marker $block[0]
    if ($block[0] -eq $Hold) {
        for ($i = 0; $i -lt 1200 -and -not (Test-Path -LiteralPath $stop); $i++) { Start-Sleep -Milliseconds 100 }
    }
    Start-Sleep -Milliseconds $FrameMilliseconds
}

$ready = "normal_stems,drum_separation,vocals_hq,vocal_dereverb"
$failed = ""
if ($Outcome -eq "failed") {
    $ready = "normal_stems,drum_separation"
    $failed = "vocals_hq:model_source_unavailable,vocal_dereverb:model_source_unavailable"
} elseif ($Outcome -eq "cancelled") {
    $ready = "normal_stems,drum_separation"
    $failed = "vocals_hq:cancelled,vocal_dereverb:cancelled"
}
$reason = @{ ok = ""; failed = "component_failed"; cancelled = "cancelled" }[$Outcome]
[IO.File]::WriteAllText((Join-Path $state "installer_result.env"),
    "STATUS=$Outcome`r`nSTATUS_REASON=$reason`r`nBACKEND=directml`r`nCOMPONENTS_READY=$ready`r`nCOMPONENTS_FAILED=$failed`r`n", $utf8)
[IO.File]::WriteAllText((Join-Path $state "bootstrap.env"), (@(
    "STATUS=ok", "BACKEND=directml", "FFMPEG_SOURCE=download",
    "INSTALLED_SCRIPTS_BYTES=12582912", "INSTALLED_RUNTIME_BYTES=2684354560",
    "INSTALLED_MODELS_BYTES=2254857830", "INSTALLED_TOTAL_BYTES=4951795302") -join "`r`n") + "`r`n", $utf8)
