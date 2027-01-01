# Support Bundle from Setup: one ZIP on the desktop, without REAPER and without
# STEMwerk's Python. The privacy rules are those of the bundle in REAPER: no user
# name, no computer name, no project or media paths.
param(
    [Parameter(Mandatory = $true)][string]$RuntimeBase,
    [Parameter(Mandatory = $true)][string]$ResultFile,
    [string]$SetupVersion = "",
    [string]$SetupLog = "",
    [string]$Bootstrap = "",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$maximumBytes = 4MB

# Longest first, so a profile path is replaced before the user name inside it.
$replacements = New-Object System.Collections.Generic.List[object]
function Add-Replacement([string]$Pattern, [string]$With) {
    $replacements.Add(@($Pattern, $With))
}
function ConvertTo-PathPattern([string]$Path) {
    $parts = @($Path.TrimEnd('\', '/') -split '[\\/]' | ForEach-Object { [regex]::Escape($_) })
    return $parts -join '[\\/]+'
}

$separator = '[\\/]+'
foreach ($home_ in @($env:USERPROFILE, $env:HOME)) {
    if ($home_ -and $home_.Length -gt 3) { Add-Replacement (ConvertTo-PathPattern $home_) "[HOME_DIR]" }
}
Add-Replacement ("[A-Za-z]:" + $separator + "Users" + $separator + "[^\\/\r\n""']+") "[HOME_DIR]"
# Media and project files, wherever they are. A path may hold spaces.
$pathStart = "(?:[A-Za-z]:|\\\\|\[HOME_DIR\])[\\/]"
Add-Replacement ($pathStart + "[^""'\r\n]*?\.(?:rpp-bak|rpp)\b") "[PROJECT_FILE]"
Add-Replacement ($pathStart + "[^""'\r\n]*?\.(?:wav|wave|flac|mp3|ogg|aif|aiff|m4a|aac|wv|opus|mid|midi|mp4|mov)\b") "[MEDIA_FILE]"
foreach ($pair in @(@($env:USERNAME, "[USER]"), @($env:COMPUTERNAME, "[HOST_NAME]"))) {
    if ($pair[0] -and $pair[0].Length -ge 3) {
        Add-Replacement ("(?<![A-Za-z0-9])" + [regex]::Escape($pair[0]) + "(?![A-Za-z0-9])") $pair[1]
    }
}

# JSON writes a letter outside ASCII as \u00f6, and the name in a path is not recognized that way.
$jsonLetter = [Text.RegularExpressions.MatchEvaluator]{
    param($found)
    $code = [Convert]::ToInt32($found.Groups[2].Value, 16)
    if ($code -lt 128) { return $found.Value }
    $slashes = $found.Groups[1].Value
    return $slashes.Substring($(if ($slashes.Length % 2) { 1 } else { 2 })) + [string][char]$code
}

function Protect-Text([string]$Text) {
    $Text = [regex]::Replace($Text, '(\\+)u([0-9a-fA-F]{4})', $jsonLetter)
    foreach ($entry in $replacements) {
        $Text = [regex]::Replace($Text, $entry[0], $entry[1], [Text.RegularExpressions.RegexOptions]::IgnoreCase)
    }
    return $Text
}

# The end of a long log is the part that matters.
function Read-Tail([string]$Path) {
    $stream = New-Object IO.FileStream($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $cut = $stream.Length -gt $maximumBytes
        if ($cut) { [void]$stream.Seek(-$maximumBytes, [IO.SeekOrigin]::End) }
        $reader = New-Object IO.StreamReader($stream, $utf8, $true)
        $text = $reader.ReadToEnd()
        # The first line is cut too, maybe inside a path, where a user name is not recognized.
        if ($cut) { $text = $text -replace '\A[^\r\n]*', '' }
        return $text
    } finally {
        $stream.Dispose()
    }
}

function Add-Section([System.Collections.Generic.List[string]]$Report, [string]$Title, [scriptblock]$Values) {
    $Report.Add("")
    $Report.Add("[$Title]")
    try {
        foreach ($line in (& $Values)) { $Report.Add([string]$line) }
    } catch {
        $Report.Add("not available: " + $_.Exception.Message)
    }
}

$stage = Join-Path ([IO.Path]::GetTempPath()) ("stemwerk-support-" + [Guid]::NewGuid().ToString("N"))
[void][IO.Directory]::CreateDirectory($stage)
try {
    $report = New-Object System.Collections.Generic.List[string]
    $report.Add("STEMwerk Setup support bundle")
    $report.Add("setup_version=" + $SetupVersion)
    $report.Add("created=" + (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"))
    Add-Section $report "windows" {
        $os = Get-CimInstance Win32_OperatingSystem
        "name=" + $os.Caption
        "version=" + $os.Version
        "architecture=" + $os.OSArchitecture
    }
    Add-Section $report "graphics" {
        foreach ($card in Get-CimInstance Win32_VideoController) {
            "adapter=" + $card.Name + " driver=" + $card.DriverVersion
        }
    }
    Add-Section $report "disk" {
        foreach ($path in @($RuntimeBase, $env:SystemRoot) | Sort-Object { [IO.Path]::GetPathRoot($_) } -Unique) {
            $drive = New-Object IO.DriveInfo([IO.Path]::GetPathRoot($path))
            "{0} free_bytes={1} total_bytes={2}" -f $drive.Name, $drive.AvailableFreeSpace, $drive.TotalSize
        }
    }
    Add-Section $report "visual_cpp" {
        if (-not $Bootstrap -or -not (Test-Path -LiteralPath $Bootstrap)) { "not checked"; return }
        $state = Join-Path $stage "vcpp.env"
        & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Bootstrap `
            -RuntimeBase $RuntimeBase -Mode vcpp-check -StateFile $state -LogFile (Join-Path $stage "vcpp.log") | Out-Null
        Get-Content -LiteralPath $state
        Remove-Item -LiteralPath $state, (Join-Path $stage "vcpp.log") -Force -ErrorAction SilentlyContinue
    }
    [IO.File]::WriteAllText((Join-Path $stage "report.txt"), (Protect-Text ($report -join "`r`n")) + "`r`n", $utf8)

    $sources = @()
    foreach ($folder in @("logs", "state")) {
        $path = Join-Path $RuntimeBase $folder
        if (Test-Path -LiteralPath $path) {
            $sources += @(Get-ChildItem -LiteralPath $path -File | Where-Object { $_.Extension -in ".log", ".env", ".json", ".jsonl", ".txt" } |
                ForEach-Object { @{ From = $_.FullName; As = "$folder\$($_.Name)" } })
        }
    }
    if ($SetupLog -and (Test-Path -LiteralPath $SetupLog)) { $sources += @{ From = $SetupLog; As = "setup-log.txt" } }
    foreach ($source in $sources) {
        try {
            $target = Join-Path $stage $source.As
            [void][IO.Directory]::CreateDirectory((Split-Path -Parent $target))
            [IO.File]::WriteAllText($target, (Protect-Text (Read-Tail $source.From)), $utf8)
        } catch {}
    }

    if (-not $OutDir) { $OutDir = [Environment]::GetFolderPath("Desktop") }
    [void][IO.Directory]::CreateDirectory($OutDir)
    $zip = Join-Path $OutDir ("STEMwerk-Support-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".zip")
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    # Entry by entry: CreateFromDirectory in Windows PowerShell writes backslashes.
    $archive = [IO.Compression.ZipFile]::Open($zip, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in Get-ChildItem -LiteralPath $stage -Recurse -File) {
            $name = $file.FullName.Substring($stage.Length + 1).Replace('\', '/')
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, $name)
        }
    } finally {
        $archive.Dispose()
    }
    [IO.File]::WriteAllText($ResultFile, $zip, $utf8)
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}
