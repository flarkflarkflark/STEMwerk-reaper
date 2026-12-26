param(
    [string]$RuntimeBase = "",
    [string]$StateFile = "",
    [string]$LogFile = "",
    [string]$Mode = "repair",
    # Set by Component Setup: the selected backend and, for verification, the DrumSep runtime.
    [string]$ComponentBackend = "",
    [string]$DrumsepSource = "",
    [switch]$VerifyDrumsepCpu
)

$ErrorActionPreference = "SilentlyContinue"

function LogLine([string]$Message) {
    if (-not [string]::IsNullOrWhiteSpace($LogFile)) {
        try {
            $stream = New-Object IO.FileStream($LogFile, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)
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

if ([string]::IsNullOrWhiteSpace($RuntimeBase)) {
    Write-Error "Missing runtime base"
    exit 1
}

$RuntimeBase = Normalize-WindowsPath $RuntimeBase

if ([string]::IsNullOrWhiteSpace($StateFile)) {
    $StateFile = Join-NormalizedWindowsPath $RuntimeBase @("state", "bootstrap.env")
}
if ([string]::IsNullOrWhiteSpace($LogFile)) {
    $LogFile = Join-NormalizedWindowsPath $RuntimeBase @("logs", "bootstrap.log")
}

$StateFile = Normalize-WindowsPath $StateFile
$LogFile = Normalize-WindowsPath $LogFile

New-Item -ItemType Directory -Force -Path (Join-NormalizedWindowsPath $RuntimeBase @("state")) | Out-Null
New-Item -ItemType Directory -Force -Path (Join-NormalizedWindowsPath $RuntimeBase @("logs")) | Out-Null
New-Item -ItemType Directory -Force -Path (Join-NormalizedWindowsPath $RuntimeBase @("bin")) | Out-Null
New-Item -ItemType Directory -Force -Path (Join-NormalizedWindowsPath $RuntimeBase @("ffmpeg")) | Out-Null
New-Item -ItemType Directory -Force -Path (Join-NormalizedWindowsPath $RuntimeBase @("python")) | Out-Null

$status = "ok"
$statusReason = ""
$audioSeparatorVersion = "0.24.4"
$drumsepAudioSeparatorVersion = "0.34.1"
$drumsepNumpyVersion = "2.4.6"
$drumsepOnnxRuntimeVersion = "1.26.0"
$drumsepOnnxVersion = "1.21.0"
$drumsepOnnx2TorchVersion = "1.5.15"
$drumsepOnnx2TorchPy313Version = "1.6.0"
$drumsepTorchVersion = "2.12.0"
$drumsepTorchVisionVersion = "0.27.0"
$drumsepLlvmliteVersion = "0.47.0"
$drumsepNumbaVersion = "0.65.1"
$drumsepLibrosaVersion = "0.11.0"
$drumsepDirectMlLibrosaVersion = "0.11.0"
$drumsepDirectMlSamplerateVersion = "0.1.0"
$drumsepDirectMlSoundFileVersion = "0.14.0"
$drumsepModelEntryName = "MDX23C Model: DrumSep 6stem | (by aufr33 & jarredou)"
$drumsepModelFileName = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt"
$drumsepModelYamlName = "aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml"
# Both URLs are pinned to immutable upstream commits (not "main"/floating
# refs); both verified (2026-09-15) to still serve the exact validated
# bytes in $drumsepModelCkptSha256/$drumsepModelYamlSha256 below, which
# EnsureDrumsepAssets enforces fail-closed after every download.
$drumsepModelCkptUrl = "https://huggingface.co/KitsuneX07/Music_Source_Sepetration_Models/resolve/8309883c6b3fecc360fff24c932dcc588f8c23c2/multi_stem_models/aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.ckpt?download=true"
$drumsepModelYamlUrl = "https://raw.githubusercontent.com/TRvlvr/application_data/adea29c9fdbd2fa115a208965d00a6f03cdfde96/mdx_model_data/mdx_c_configs/aufr33-jarredou_DrumSep_model_mdx23c_ep_141_sdr_10.8059.yaml"
$drumsepModelCkptMinimumBytes = 104857600
$drumsepModelYamlMinimumBytes = 128
$drumsepModelCkptSha256 = "d2a4aa53eb584d21eead358a4e66d1882ad182911be018f052b5da73be9096d0"
$drumsepModelYamlSha256 = "440a13f67461b2cdad2bb1cb86c08ff27a8ec53093c4a24d4d7fc2c19cb9f5f5"
# NVIDIA CUDA is deliberately pinned through its own $torchCuda*/$torchCudaSuffix
# variables, independent of $torchVersion/$torchVisionVersion/$torchAudioVersion
# below. The newest published torch-directml build (0.2.5.dev240914) hard-pins
# torch==2.4.1/torchvision==0.19.1, so the shared trio must stay untouched for
# DirectML/CPU; only the CUDA-specific variables move to the Blackwell-capable
# (sm_120) cu128 stack. Do not collapse these back into one shared variable set.
$torchVersion = "2.4.1"
$torchVisionVersion = "0.19.1"
$torchAudioVersion = "2.4.1"
$torchCudaVersion = "2.7.1"
$torchVisionCudaVersion = "0.22.1"
$torchAudioCudaVersion = "2.7.1"
$torchCudaSuffix = "+cu128"
$torchCudaTag = $torchCudaSuffix.TrimStart('+')
$torchDirectMlVersion = "0.2.5.dev240914"
$onnxRuntimeGpuVersion = "1.24.4"
$onnxRuntimeDirectMlVersion = "1.24.4"
$audioSeparatorOk = $false
$stemwerkCoreOk = $false
$samplerateOk = $false
$juliusOk = $false
$torchAudioOk = $false
$pytorchCpuIndex = "https://download.pytorch.org/whl/cpu"
$pytorchCudaIndex = "https://download.pytorch.org/whl/cu128"
$package = "audio-separator==$audioSeparatorVersion"
$coreExtra = ""
$profile = "windows-cpu"
$backend = "cpu"
$backendReason = ""
$python = $null
$ffmpeg = $null
$venvPy = Join-NormalizedWindowsPath $RuntimeBase @(".venv", "Scripts", "python.exe")
$installerMode = ($env:STEMWERK_INSTALLER -eq "1")
$bundledRuntimeMode = ($env:STEMWERK_BUNDLED_RUNTIME -eq "1")
$offlineBundledAllmodelsMode = ($env:STEMWERK_OFFLINE_BUNDLED_ALLMODELS -eq "1")
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$bundledRuntimeDir = Join-NormalizedWindowsPath $scriptRoot @("_bundled")
$pythonInstallerFileName = "python-3.11.8-amd64.exe"
$pythonInstallerUrl = "https://www.python.org/ftp/python/3.11.8/$pythonInstallerFileName"
$ffmpegArchiveFileName = "ffmpeg-release-essentials.zip"
# The same fixed file as in the bundled installer (installer/windows/fetch_runtime_assets.ps1),
# from the builder's own releases on GitHub. The builder's website can be a hundred times slower;
# it is only used when GitHub does not work, and serves whatever is the latest release there.
$ffmpegArchiveUrl = "https://github.com/GyanD/codexffmpeg/releases/download/9.0.1/ffmpeg-9.0.1-essentials_build.zip"
$ffmpegArchiveSha256 = "fec81ae03971d9dd4be3ebe02e263bd2ec1d789483f931bdba5f5715e65da2e9"
$ffmpegFallbackUrl = "https://www.gyan.dev/ffmpeg/builds/$ffmpegArchiveFileName"
$bundledPythonInstaller = Join-NormalizedWindowsPath $bundledRuntimeDir @("python", $pythonInstallerFileName)
$bundledFfmpegZip = Join-NormalizedWindowsPath $bundledRuntimeDir @("ffmpeg", $ffmpegArchiveFileName)
$script:FfmpegSource = "missing"
$script:FfmpegValidated = $false
$script:FfmpegValidationReason = "ffmpeg_path_missing"
$script:FfprobePath = ""
$bundledWheelsDir = Join-NormalizedWindowsPath $bundledRuntimeDir @("wheels")
$bundledDrumsepWheelsDir = Join-NormalizedWindowsPath $bundledRuntimeDir @("drumsep-wheels")
$bundledDrumsepModelsDir = Join-NormalizedWindowsPath $bundledRuntimeDir @("drumsep-models")
$bundledCoreDir = Join-NormalizedWindowsPath $scriptRoot @("vendor", "stemwerk-core")
$bundledJuliusDir = Join-NormalizedWindowsPath $scriptRoot @("vendor", "julius")
$constraintsDir = Join-NormalizedWindowsPath $scriptRoot @("constraints")
$baseConstraints = Join-NormalizedWindowsPath $constraintsDir @("base.txt")
$cudaConstraints = Join-NormalizedWindowsPath $constraintsDir @("cuda.txt")
$directmlConstraints = Join-NormalizedWindowsPath $constraintsDir @("directml.txt")
$allowPypiCore = ($env:STEMWERK_ALLOW_PYPI_CORE -eq "1")
$supportedPythonText = "3.11 or 3.12"
$script:DrumsepOfflinePayloadStatus = if ($offlineBundledAllmodelsMode) { "pending" } else { "" }
$script:DrumsepOfflinePayloadSource = if ($offlineBundledAllmodelsMode) { "bundled" } else { "" }
$script:DrumsepOfflinePayloadReason = ""
$script:DrumsepModelSource = ""
$script:DrumsepRuntimeWheelSource = ""

function Measure-StemwerkInstalledFootprint([string]$ScriptRoot, [string]$RuntimeRoot) {
    if ([string]::IsNullOrWhiteSpace($ScriptRoot) -or [string]::IsNullOrWhiteSpace($RuntimeRoot)) {
        return $null
    }
    if (-not (Test-Path -LiteralPath $ScriptRoot -PathType Container)) { return $null }
    if (-not (Test-Path -LiteralPath $RuntimeRoot -PathType Container)) { return $null }

    try {
        $scriptRootFull = [System.IO.Path]::GetFullPath($ScriptRoot).TrimEnd('\')
        $runtimeRootFull = [System.IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\')
        $bundledRootFull = [System.IO.Path]::GetFullPath((Join-Path $scriptRootFull "_bundled")).TrimEnd('\')
        $modelsRootFull = [System.IO.Path]::GetFullPath((Join-Path $runtimeRootFull "models")).TrimEnd('\')
        $seenTotalPaths = @{}

        $measureTree = {
            param(
                [string]$Root,
                [string]$ExcludedRoot,
                [string]$ClassifiedModelsRoot,
                [hashtable]$SeenPaths
            )

            [int64]$primaryBytes = 0
            [int64]$modelBytes = 0
            [int64]$uniqueTotalBytes = 0
            $stack = New-Object 'System.Collections.Generic.Stack[string]'
            $stack.Push($Root)

            while ($stack.Count -gt 0) {
                $directory = $stack.Pop()
                if ($ExcludedRoot -and $directory.Equals($ExcludedRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                    continue
                }

                $entries = [System.IO.Directory]::GetFileSystemEntries($directory)
                foreach ($entry in $entries) {
                    $attributes = [System.IO.File]::GetAttributes($entry)
                    if (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                        continue
                    }
                    if (($attributes -band [System.IO.FileAttributes]::Directory) -ne 0) {
                        $entryDirectory = [System.IO.Path]::GetFullPath($entry).TrimEnd('\')
                        if (-not $ExcludedRoot -or -not $entryDirectory.Equals($ExcludedRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                            $stack.Push($entryDirectory)
                        }
                        continue
                    }

                    $filePath = [System.IO.Path]::GetFullPath($entry)
                    [int64]$fileBytes = (New-Object System.IO.FileInfo($filePath)).Length
                    $isModelFile = $ClassifiedModelsRoot -and $filePath.StartsWith(
                        $ClassifiedModelsRoot + '\',
                        [System.StringComparison]::OrdinalIgnoreCase
                    )
                    if ($isModelFile) {
                        $modelBytes += $fileBytes
                    } else {
                        $primaryBytes += $fileBytes
                    }

                    $pathKey = $filePath.ToLowerInvariant()
                    if (-not $SeenPaths.ContainsKey($pathKey)) {
                        $SeenPaths[$pathKey] = $true
                        $uniqueTotalBytes += $fileBytes
                    }
                }
            }

            return [pscustomobject]@{
                PrimaryBytes = $primaryBytes
                ModelBytes = $modelBytes
                UniqueTotalBytes = $uniqueTotalBytes
            }
        }

        $scriptResult = & $measureTree $scriptRootFull $bundledRootFull "" $seenTotalPaths
        $runtimeResult = & $measureTree $runtimeRootFull "" $modelsRootFull $seenTotalPaths
        if ($null -eq $scriptResult -or $null -eq $runtimeResult) { return $null }

        return [pscustomobject]@{
            ScriptsBytes = [int64]$scriptResult.PrimaryBytes
            RuntimeBytes = [int64]$runtimeResult.PrimaryBytes
            ModelsBytes = [int64]$runtimeResult.ModelBytes
            TotalBytes = [int64]$scriptResult.UniqueTotalBytes + [int64]$runtimeResult.UniqueTotalBytes
        }
    } catch {
        return $null
    }
}

function TestCoreSourceBundle([string]$Root) {
    if ([string]::IsNullOrWhiteSpace($Root)) { return $false }
    if (-not (Test-Path -LiteralPath $Root)) { return $false }
    return (
        (Test-Path -LiteralPath (Join-Path $Root "pyproject.toml")) -and
        (Test-Path -LiteralPath (Join-Path $Root "src\\stemwerk_core\\__init__.py")) -and
        (Test-Path -LiteralPath (Join-Path $Root "src\\stemwerk_core\\separator.py"))
    )
}

function WriteState([string]$State, [string]$Reason) {
    $lines = @()
    $lines += "STATUS=$State"
    if (-not [string]::IsNullOrWhiteSpace($Reason)) { $lines += "STATUS_REASON=$Reason" }
    if ($installerMode) { $lines += "INSTALLER=1" }
    if (-not [string]::IsNullOrWhiteSpace($RuntimeBase)) { $lines += "RUNTIME_BASE=$RuntimeBase" }
    [IO.File]::WriteAllLines($StateFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}

function Remove-RuntimeTree([string]$Path) {
    # Windows PowerShell follows junctions in Remove-Item -Recurse. Links are
    # removed as links so nothing outside this tree is ever touched.
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if (-not $item) { return }
    try {
        if ($item.PSIsContainer) {
            if (-not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force) {
                    Remove-RuntimeTree $child.FullName
                }
            }
            [IO.Directory]::Delete($item.FullName, $false)
        } else {
            if ($item.IsReadOnly) { $item.IsReadOnly = $false }
            [IO.File]::Delete($item.FullName)
        }
    } catch {
        LogLine ("Could not remove " + $item.FullName + ": " + $_.Exception.Message)
    }
}

function Test-DrumSeparationDeselected {
    $path = Join-Path $RuntimeBase "state\components.json"
    if (-not (Test-Path -LiteralPath $path)) { return $false }
    try {
        $data = Get-Content -LiteralPath $path -Encoding UTF8 -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
    } catch {
        return $false
    }
    return (@($data.selected) -notcontains "drum_separation")
}

function Write-Verdict([string]$Value) {
    # Raw UTF-8 bytes: the console code page would mangle a path with other letters.
    $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes("STEMWERK_VERDICT=" + $Value + "`r`n")
    $stdout = [Console]::OpenStandardOutput()
    $stdout.Write($bytes, 0, $bytes.Length)
    $stdout.Flush()
}

function Set-Status([string]$State, [string]$Reason) {
    # The first failure wins and must outlive this function's scope.
    if ($script:status -eq "ok") {
        $script:status = $State
        $script:statusReason = $Reason
        LogLine "STATUS=$State REASON=$Reason"
        WriteState $State $Reason
    }
}

function LogProgress([string]$Message) {
    if ([string]::IsNullOrWhiteSpace($Message)) { return }
    LogLine $Message
    if ($installerMode) { Write-Host $Message }
}

function LogStatusDetail([string]$Message) {
    if ([string]::IsNullOrWhiteSpace($Message)) { return }
    LogProgress ("STEMWERK_STATUS detail=" + $Message)
}

function Test-SetupCancelRequested {
    return [bool]($env:STEMWERK_CANCEL_FILE -and (Test-Path -LiteralPath $env:STEMWERK_CANCEL_FILE))
}

# What the install page shows while a file comes in: written whole, then moved into place.
function Write-DownloadStatus([string]$Name, [long]$Received, [long]$Total) {
    $path = $env:STEMWERK_DOWNLOAD_STATUS
    if ([string]::IsNullOrWhiteSpace($path)) { return }
    try {
        [IO.File]::WriteAllText($path + ".tmp", ("FILE=$Name`r`nBYTES=$Received`r`nTOTAL=$Total`r`n"),
            (New-Object System.Text.UTF8Encoding($false)))
        Move-Item -LiteralPath ($path + ".tmp") -Destination $path -Force -ErrorAction Stop
    } catch {
    }
}

# Waits for one network operation; gives up when Setup is canceled or nothing arrives.
function Wait-DownloadTask($Task, $Request, [int]$TimeoutSec) {
    $quiet = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        try { $done = $Task.Wait(200) } catch {
            $inner = $_.Exception
            while ($inner.InnerException -and -not ($inner -is [Net.WebException])) { $inner = $inner.InnerException }
            throw $inner
        }
        if ($done) { return $Task.Result }
        if (Test-SetupCancelRequested) {
            $Request.Abort()
            throw (New-Object OperationCanceledException("download_cancelled"))
        }
        if ($quiet.Elapsed.TotalSeconds -ge $TimeoutSec) {
            $Request.Abort()
            throw (New-Object Net.WebException("The download stopped responding.", [Net.WebExceptionStatus]::Timeout))
        }
    }
}

# Every file the bootstrap downloads itself comes through here. Invoke-WebRequest -OutFile in
# Windows PowerShell is many times slower than the connection. The caller removes what a
# failed or canceled download left behind.
function Invoke-StemwerkDownload([string]$Url, [string]$TargetPath, [string]$Name, [int]$TimeoutSec = 120, [int]$MaximumRedirection = 5) {
    if (Test-SetupCancelRequested) { throw (New-Object OperationCanceledException("download_cancelled")) }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $request = [Net.WebRequest]::Create($Url)
    $request.UserAgent = "STEMwerk-Setup"
    $request.MaximumAutomaticRedirections = $MaximumRedirection
    $request.Proxy = [Net.WebRequest]::GetSystemWebProxy()
    $request.Proxy.Credentials = [Net.CredentialCache]::DefaultCredentials
    $response = $null
    $source = $null
    $target = $null
    try {
        $response = Wait-DownloadTask $request.GetResponseAsync() $request $TimeoutSec
        $total = [long]$response.ContentLength
        $source = $response.GetResponseStream()
        $target = New-Object IO.FileStream($TargetPath, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::Read)
        $buffer = New-Object byte[] 262144
        $received = [long]0
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $shown = [Diagnostics.Stopwatch]::StartNew()
        Write-DownloadStatus $Name 0 $total
        while ($true) {
            $count = Wait-DownloadTask $source.ReadAsync($buffer, 0, $buffer.Length) $request $TimeoutSec
            if ($count -le 0) { break }
            $target.Write($buffer, 0, $count)
            $received += $count
            if ($shown.ElapsedMilliseconds -ge 300) {
                if (Test-SetupCancelRequested) {
                    $request.Abort()
                    throw (New-Object OperationCanceledException("download_cancelled"))
                }
                Write-DownloadStatus $Name $received $total
                $shown.Restart()
            }
        }
        if ($total -ge 0 -and $received -ne $total) {
            throw (New-Object Net.WebException("The download ended early.", [Net.WebExceptionStatus]::ReceiveFailure))
        }
        $seconds = [Math]::Max(0.001, $clock.Elapsed.TotalSeconds)
        LogLine ("Downloaded {0}: {1} bytes in {2:N1} s ({3:N1} MB/s)" -f $Name, $received, $seconds, ($received / 1e6 / $seconds))
        return [int]$response.StatusCode
    } finally {
        if ($target) { $target.Dispose() }
        if ($source) { $source.Dispose() }
        if ($response) { $response.Dispose() }
        if ($env:STEMWERK_DOWNLOAD_STATUS) {
            Remove-Item -LiteralPath $env:STEMWERK_DOWNLOAD_STATUS -Force -ErrorAction SilentlyContinue
        }
    }
}

# True only for a file with a valid signature from exactly this publisher.
function Test-SignedBy([string]$Path, [string]$Publisher) {
    try {
        Import-Module (Join-Path $PSHOME "Modules\Microsoft.PowerShell.Security") -ErrorAction SilentlyContinue
        $signature = Get-AuthenticodeSignature -LiteralPath $Path -ErrorAction Stop
    } catch {
        LogLine ("Signature check could not run: " + $_.Exception.Message)
        return $false
    }
    $subject = if ($signature.SignerCertificate) { [string]$signature.SignerCertificate.Subject } else { "" }
    LogLine ("Signature of " + (Split-Path -Leaf $Path) + ": " + $signature.Status + " " + $subject)
    $pattern = '(^|,\s*)O="?' + [regex]::Escape($Publisher) + '"?(,|$)'
    return ([string]$signature.Status -eq "Valid" -and $subject -cmatch $pattern)
}

# Windows' own library loader, made in memory. Add-Type needs csc.exe, and Setup could not start
# that on a computer with damaged Visual C++ files; the test then said nothing at all.
function New-LibraryLoader {
    $name = New-Object Reflection.AssemblyName("StemwerkSetup")
    $assembly = [Reflection.Emit.AssemblyBuilder]::DefineDynamicAssembly($name, [Reflection.Emit.AssemblyBuilderAccess]::Run)
    $type = $assembly.DefineDynamicModule("StemwerkSetup").DefineType("StemwerkSetup.Loader", "Public,Class")
    $import = [Runtime.InteropServices.DllImportAttribute]
    $fields = [Reflection.FieldInfo[]]@($import.GetField("SetLastError"), $import.GetField("PreserveSig"), $import.GetField("CharSet"))
    $values = [object[]]@($true, $true, [Runtime.InteropServices.CharSet]::Unicode)
    foreach ($call in @(
        @("LoadLibraryExW", [IntPtr], [Type[]]@([string], [IntPtr], [uint32])),
        @("FreeLibrary", [bool], [Type[]]@([IntPtr])),
        @("SetErrorMode", [uint32], [Type[]]@([uint32]))
    )) {
        $method = $type.DefineMethod($call[0], "Public,Static", $call[1], $call[2])
        $method.SetCustomAttribute((New-Object Reflection.Emit.CustomAttributeBuilder(
            $import.GetConstructor([Type[]]@([string])), [object[]]@("kernel32.dll"), $fields, $values)))
    }
    return $type.CreateType()
}

# True for a file that at least starts as a Windows library; one full of zeros does not.
function Test-LibraryHeader([string]$Path) {
    try {
        $bytes = [IO.File]::ReadAllBytes($Path)
        if ($bytes.Length -lt 64 -or $bytes[0] -ne 0x4D -or $bytes[1] -ne 0x5A) { return $false }
        $start = [BitConverter]::ToInt32($bytes, 60)
        if ($start -lt 64 -or $start -gt $bytes.Length - 6) { return $false }
        return ([BitConverter]::ToUInt32($bytes, $start) -eq 0x4550)
    } catch {
        LogLine ("Could not read " + $Path + ": " + $_.Exception.Message)
        return $true
    }
}

# Loads the Visual C++ files themselves, the way PyTorch will. The registry has said "installed"
# while all four files were filled with zeros; it is only extra information.
function Test-VisualCppRuntime {
    # Setup runs the installation in a 32-bit PowerShell. That one can read the 64-bit files,
    # through this other name of System32, but not load them.
    $other = [Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess
    $directory = $env:STEMWERK_VCPP_DIR
    if (-not $directory) {
        $directory = Join-Path $env:windir $(if ($other) { "Sysnative" } else { "System32" })
    }
    $loader = $null
    if (-not $other) {
        try {
            $loader = New-LibraryLoader
            # No Windows error box for a damaged file.
            [void]$loader::SetErrorMode(0x8001)
        } catch {
            # The start of each file still shows whether it is a library at all.
            LogLine ("Visual C++ load test could not run: " + $_.Exception.Message)
            $loader = $null
        }
    }
    $missing = @()
    $damaged = @()
    $version = [version]"0.0"
    foreach ($name in "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "vcomp140.dll") {
        $path = Join-Path $directory $name
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { $missing += $name; continue }
        if (-not (Test-LibraryHeader $path)) {
            LogLine ("Visual C++ file is damaged: " + $name)
            $damaged += $name
            continue
        }
        if ($loader) {
            $module = $loader::LoadLibraryExW($path, [IntPtr]::Zero, 8)
            $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
            if ($module -eq [IntPtr]::Zero) {
                LogLine ("Visual C++ file does not load: " + $name + " error=" + $code)
                $damaged += $name
                continue
            }
            [void]$loader::FreeLibrary($module)
        }
        if ($name -eq "msvcp140.dll") {
            $info = (Get-Item -LiteralPath $path).VersionInfo
            $version = New-Object Version($info.FileMajorPart, $info.FileMinorPart, $info.FileBuildPart, $info.FilePrivatePart)
        }
    }
    $state = if ($damaged.Count -gt 0) { "damaged" }
        elseif ($missing.Count -gt 0) { "missing" }
        elseif ($version -lt [version]"14.40.0.0") { "old" }
        else { "ok" }
    return @{ State = $state; Version = [string]$version; Files = (@($damaged) + @($missing)) -join "," }
}

function Get-VisualCppRegistryVersion {
    foreach ($path in "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64",
            "HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\X64") {
        try {
            $entry = Get-ItemProperty -Path $path -ErrorAction Stop
            if ($entry.Installed -eq 1) { return [version](([string]$entry.Version) -replace '^v', '') }
        } catch {
        }
    }
    return $null
}

# Repair when this version, or a newer one, is already registered but its files do not load.
function Get-VisualCppAction([version]$Registered, [version]$Package) {
    if ($Registered -and $Package -and $Registered -ge $Package) { return "/repair" }
    return "/install"
}

function Get-VisualCppOutcome([int]$ExitCode) {
    if ($ExitCode -eq 0 -or $ExitCode -eq 1638) { return "installed" }
    if ($ExitCode -eq 3010 -or $ExitCode -eq 1641) { return "restart" }
    # The person said no to Windows, or closed Microsoft's window.
    if (@(1602, 1223, -2147023294, -2147023673) -contains $ExitCode) { return "refused" }
    return "failed"
}

# Downloads Microsoft's package, checks who signed it and runs it. Only a new load test decides
# whether it helped.
function Install-VisualCppRuntime([string]$Url = "https://aka.ms/vc14/vc_redist.x64.exe") {
    $folder = Join-Path $RuntimeBase "bin"
    $partial = Join-Path $folder "vc_redist.x64.exe.partial"
    $package = Join-Path $folder "vc_redist.x64.exe"
    try {
        [void][IO.Directory]::CreateDirectory($folder)
        Invoke-StemwerkDownload $Url $partial "vc_redist.x64.exe" | Out-Null
        if (-not (Test-SignedBy $partial "Microsoft Corporation")) { return "bad_signature" }
        Move-Item -LiteralPath $partial -Destination $package -Force -ErrorAction Stop
    } catch {
        if ($_.Exception -is [OperationCanceledException]) { return "cancelled" }
        LogLine ("Visual C++ download failed: " + $_.Exception.Message)
        return "download_failed"
    } finally {
        Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
    }
    $info = (Get-Item -LiteralPath $package).VersionInfo
    $packageVersion = New-Object Version($info.FileMajorPart, $info.FileMinorPart, $info.FileBuildPart, $info.FilePrivatePart)
    $action = Get-VisualCppAction (Get-VisualCppRegistryVersion) $packageVersion
    LogLine ("Visual C++ package " + $packageVersion + ": " + $action)
    Write-DownloadStatus "vc_redist.x64.exe /run" 0 0
    try {
        $process = Start-Process -FilePath $package -ArgumentList $action, "/passive", "/norestart" -PassThru -Wait -ErrorAction Stop
        LogLine ("Visual C++ package exit=" + $process.ExitCode)
        return (Get-VisualCppOutcome $process.ExitCode)
    } catch {
        LogLine ("Visual C++ package did not start: " + $_.Exception.Message)
        return "refused"
    } finally {
        Remove-Item -LiteralPath $package -Force -ErrorAction SilentlyContinue
        if ($env:STEMWERK_DOWNLOAD_STATUS) {
            Remove-Item -LiteralPath $env:STEMWERK_DOWNLOAD_STATUS -Force -ErrorAction SilentlyContinue
        }
    }
}

# Setup asks these two before it downloads anything; the answer goes to -StateFile.
if ($Mode -eq "vcpp-check" -or $Mode -eq "vcpp-install") {
    $lines = @()
    # Setup waits for the answer file, so it is written whatever happens.
    try {
        if ($Mode -eq "vcpp-install") {
            $env:STEMWERK_CANCEL_FILE = Join-Path $RuntimeBase "state\installer_cancel.flag"
            $env:STEMWERK_DOWNLOAD_STATUS = Join-Path $RuntimeBase "logs\download_status.env"
            $lines += "INSTALL=" + (Install-VisualCppRuntime)
        }
        $check = Test-VisualCppRuntime
        $lines += "STATE=" + $check.State
        $lines += "VERSION=" + $check.Version
        $lines += "FILES=" + $check.Files
    } catch {
        LogLine ("Visual C++ step failed: " + $_.Exception.Message)
    } finally {
        LogLine ("Visual C++ check: " + ($lines -join " ") + " registry=" + (Get-VisualCppRegistryVersion))
        [IO.File]::WriteAllLines($StateFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
    }
    exit 0
}

function WriteBootstrapGuard([string]$GuardStatus, [string]$GuardReason, [string]$GuardPid) {
    if ([string]::IsNullOrWhiteSpace($RuntimeBase)) { return }
    $guardPath = Join-NormalizedWindowsPath $RuntimeBase @("state", "bootstrap.guard")
    $timestamp = [int][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    $scriptPath = $PSCommandPath
    $pidValue = if ($PSBoundParameters.ContainsKey("GuardPid")) { $GuardPid } else { [string]$PID }
    $lines = @(
        "STATUS=$GuardStatus",
        "REASON=$GuardReason",
        "SCRIPT_PATH=$scriptPath",
        "UPDATED_AT=$timestamp",
        "PID=$pidValue"
    )
    [IO.File]::WriteAllLines($guardPath, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}

function TestRuntimeWritable([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    try {
        New-Item -ItemType Directory -Force -Path $Path | Out-Null
        $probe = Join-Path $Path ".stemwerk_write_test"
        Set-Content -LiteralPath $probe -Value "ok" -Encoding UTF8 -Force
        Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
        return $true
    } catch {
        return $false
    }
}

function LogExecutionPolicyStatus {
    $effective = "Unknown"
    try {
        $effective = [string](Get-ExecutionPolicy)
        if ([string]::IsNullOrWhiteSpace($effective)) { $effective = "Unknown" }
        LogProgress ("PowerShell execution policy (effective): " + $effective)
    } catch {
        LogLine "Execution policy effective-value probe failed"
        return $false
    }

    try {
        $policyList = Get-ExecutionPolicy -List
        if ($policyList) {
            $parts = @()
            foreach ($entry in $policyList) {
                if ($entry -and $entry.Scope -and $entry.ExecutionPolicy) {
                    $parts += ($entry.Scope + "=" + $entry.ExecutionPolicy)
                }
            }
            if ($parts.Count -gt 0) {
                LogLine ("Execution policy list: " + ($parts -join "; "))
            }
        }
    } catch {
        LogLine "Execution policy scope-list probe unavailable; effective policy remains authoritative"
    }

    if ($effective -eq "Restricted" -or $effective -eq "AllSigned") {
        LogProgress "EXECUTION_POLICY_STATUS=failed"
        LogStatusDetail ("PowerShell policy is restrictive (" + $effective + "). Manual script runs may need CurrentUser RemoteSigned.")
        Set-Status "failed" "execution_policy_restricted"
    } else {
        LogProgress "EXECUTION_POLICY_STATUS=ok"
    }
}

function LogVisualCppRuntimeStatus {
    # Issue #126: real user evidence showed Torch/ONNX Runtime native DLL
    # init failures ("c10.dll", ONNX Runtime init errors, silent CPU
    # fallback) that were actually caused by a stale Microsoft Visual C++
    # x64 Redistributable, not by anything STEMwerk installs itself.
    # Installing the current VC++ x64 redistributable resolved it. This is
    # a warn-only preflight so a future user gets a diagnosable log line
    # instead of an obscure DLL error -- it never auto-installs/downloads
    # anything and never makes an absent/stale runtime a hard setup failure
    # on its own, since a still-working install should not be blocked here.
    $minVersion = [version]"14.40.0.0"
    $installed = $false
    $versionString = "unknown"
    foreach ($path in @(
        "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\X64",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\X64"
    )) {
        try {
            $props = Get-ItemProperty -Path $path -ErrorAction Stop
            if ($props.Installed -eq 1) {
                $installed = $true
                $versionString = [string]$props.Version
                break
            }
        } catch {
        }
    }

    if (-not $installed) {
        $script:VcppRuntimeStatus = "missing"
        LogProgress "VCPP_RUNTIME_STATUS=missing"
        LogStatusDetail "Microsoft Visual C++ x64 Redistributable was not detected. If Torch/ONNX Runtime fail to initialize (DLL errors, silent CPU fallback), install the latest VC++ x64 redistributable and retry."
        return
    }

    try {
        $parsed = [version]($versionString -replace '^v', '')
        if ($parsed -lt $minVersion) {
            $script:VcppRuntimeStatus = "stale"
            LogProgress ("VCPP_RUNTIME_STATUS=stale version=" + $versionString)
            LogStatusDetail ("Installed Visual C++ x64 Redistributable (" + $versionString + ") appears outdated. If Torch/ONNX Runtime fail to initialize (DLL errors, silent CPU fallback), install the latest VC++ x64 redistributable and retry.")
        } else {
            LogProgress ("VCPP_RUNTIME_STATUS=ok version=" + $versionString)
        }
    } catch {
        LogProgress ("VCPP_RUNTIME_STATUS=ok version=" + $versionString)
    }
}

# The files decide; the registry above is only what Windows believes. Like that check this one
# only reports: Setup asks and repairs before it downloads anything.
function LogVisualCppFileStatus {
    $check = Test-VisualCppRuntime
    LogProgress ("VCPP_FILES=" + $check.State + " version=" + $check.Version + " files=" + $check.Files)
    $script:VcppRuntimeStatus = switch ($check.State) { "ok" { $null } "old" { "stale" } default { $check.State } }
}

function WriteCapabilities([string]$Path, [string]$ProfileValue, [string]$BackendValue, [string]$BackendReasonValue, [string]$PythonPathValue, [string]$FfmpegPathValue, [string]$FfprobePathValue, [string]$RuntimeBaseValue, [string]$BootstrapStatusValue, [string]$BootstrapReasonValue, [string]$VerificationValue, [string]$AudioSeparatorValue, [string]$StemwerkCoreValue, [string]$SamplerateValue, [string]$JuliusValue) {
    $lines = @()
    $lines += "CAP_VERSION=1"
    $lines += "PROFILE=$ProfileValue"
    $lines += "BACKEND=$BackendValue"
    $lines += "BACKEND_REASON=$BackendReasonValue"
    $lines += "PYTHON_PATH=$PythonPathValue"
    $lines += "FFMPEG_PATH=$FfmpegPathValue"
    $lines += "FFPROBE_PATH=$FfprobePathValue"
    $lines += "RUNTIME_BASE=$RuntimeBaseValue"
    $lines += "BOOTSTRAP_STATUS=$BootstrapStatusValue"
    $lines += "BOOTSTRAP_REASON=$BootstrapReasonValue"
    $lines += "VERIFICATION=$VerificationValue"
    $lines += "AUDIO_SEPARATOR=$AudioSeparatorValue"
    $lines += "STEMWERK_CORE=$StemwerkCoreValue"
    $lines += "SAMPLERATE=$SamplerateValue"
    $lines += "JULIUS=$JuliusValue"
    $lines += "DEVICE_NAMES="
    $tmpPath = $Path + ".tmp"
    $lastErrorMessage = ""
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            $parent = Split-Path -Parent $Path
            if (-not [string]::IsNullOrWhiteSpace($parent)) {
                New-Item -ItemType Directory -Force -Path $parent | Out-Null
            }
            [IO.File]::WriteAllLines($tmpPath, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
            if (Test-Path -LiteralPath $Path) {
                [System.IO.File]::Copy($tmpPath, $Path, $true)
                Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
            } else {
                Move-Item -Force -LiteralPath $tmpPath -Destination $Path
            }
            return $true
        } catch {
            $lastErrorMessage = $_.Exception.Message
            Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
            if ($attempt -lt 3) {
                Start-Sleep -Milliseconds (100 * $attempt)
            }
        }
    }
    LogLine ("WARN: failed to write capabilities file: " + $Path + " (" + $lastErrorMessage + ")")
    return $false
}

function Set-Progress([string]$Reason, [string]$Message) {
    if ($status -ne "ok") { return }
    if (-not [string]::IsNullOrWhiteSpace($Message)) {
        LogProgress $Message
    } elseif (-not [string]::IsNullOrWhiteSpace($Reason)) {
        LogProgress ("Progress: " + $Reason)
    }
    if (-not [string]::IsNullOrWhiteSpace($Reason)) {
        WriteState "running" $Reason
    } else {
        WriteState "running" ""
    }
}

$script:StepIndex = 0
$script:StepTotal = 5
function Step([string]$Reason, [string]$Label) {
    $script:StepIndex = $script:StepIndex + 1
    if ($script:StepIndex -gt $script:StepTotal) { $script:StepIndex = $script:StepTotal }
    $prefix = "[" + $script:StepIndex + "/" + $script:StepTotal + "] "
    Set-Progress $Reason ($prefix + $Label)
}

function GetTaskDetailMessage([string]$Description, [double]$ElapsedSeconds) {
    if ([string]::IsNullOrWhiteSpace($Description)) { return "" }

    if ($Description -like "Install audio-separator*") {
        if ($ElapsedSeconds -ge 45) {
            return "Installing audio-separator into the venv. Pip may still be resolving dependencies or unpacking wheels."
        }
        return "Installing audio-separator into the venv. This can take several minutes on slower systems or VMs."
    }
    if ($Description -eq "Install DirectML runtime") {
        return "Installing DirectML runtime packages (torch-directml and onnxruntime-directml)."
    }
    if ($Description -eq "Install PyTorch CUDA runtime") {
        return "Installing CUDA-enabled PyTorch packages into the venv."
    }
    if ($Description -eq "Install ONNX Runtime") {
        return "Installing the ONNX Runtime package required by the separator backend."
    }
    if ($Description -like "Install stemwerk-core*") {
        return "Installing the bundled stemwerk-core package into the Python environment."
    }
    if ($Description -eq "Create virtual environment") {
        return "Creating the Python virtual environment used by STEMwerk."
    }
    if ($Description -eq "Python installer") {
        return "Installing Python for the STEMwerk runtime."
    }
    if ($Description -eq "Install audio-separator runtime") {
        return "Installing separator runtime packages."
    }
    return ""
}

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

function RunHidden([string]$File, [string[]]$Arguments, [string]$Description) {
    if ([string]::IsNullOrWhiteSpace($File)) { return 1 }
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $File
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        if ([IO.Path]::GetFileName($File) -like "python*.exe") {
            # pip and the probes print paths; keep their letters intact in the log.
            $psi.StandardOutputEncoding = New-Object System.Text.UTF8Encoding($false)
            $psi.StandardErrorEncoding = New-Object System.Text.UTF8Encoding($false)
            $psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8"
        }
        $stdinSource = $null
        if ($Arguments) {
            # Multi-line "python -c" source travels over stdin, so no command-line
            # argument ever carries CR or LF.
            $launchArguments = @()
            for ($index = 0; $index -lt $Arguments.Count; $index++) {
                if ($null -eq $stdinSource -and $Arguments[$index] -ceq "-c" -and ($index + 1) -lt $Arguments.Count -and $Arguments[$index + 1] -match "[\r\n]") {
                    $stdinSource = $Arguments[$index + 1]
                    $launchArguments += "-"
                    $index++
                } else {
                    $launchArguments += $Arguments[$index]
                }
            }
            $quoted = @($launchArguments | ForEach-Object { ConvertTo-WindowsCrtArgument $_ })
            $psi.Arguments = ($quoted -join " ")
        }
        $psi.RedirectStandardInput = ($null -ne $stdinSource)
        if (-not [string]::IsNullOrWhiteSpace($Description)) {
            LogProgress ("Starting: " + $Description)
            $initialTaskDetail = GetTaskDetailMessage $Description 0
            if (-not [string]::IsNullOrWhiteSpace($initialTaskDetail)) {
                LogStatusDetail $initialTaskDetail
            }
        }
        $p = New-Object System.Diagnostics.Process
        $p.StartInfo = $psi
        $null = $p.Start()
        $lastBeat = [DateTime]::UtcNow
        $startedAt = [DateTime]::UtcNow
        $stdoutSourceId = "stemwerk.stdout." + [Guid]::NewGuid().ToString()
        $stderrSourceId = "stemwerk.stderr." + [Guid]::NewGuid().ToString()

        $stdoutAction = {
            param($sender, $eventArgs)
            if ($null -ne $eventArgs.Data) {
                try {
                    $stream = New-Object IO.FileStream($Event.MessageData, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)
                    $writer = New-Object IO.StreamWriter($stream, (New-Object System.Text.UTF8Encoding($false)))
                    try { $writer.WriteLine($eventArgs.Data) } finally { $writer.Dispose() }
                } catch {
                }
            }
        }
        $stderrAction = {
            param($sender, $eventArgs)
            if ($null -ne $eventArgs.Data) {
                try {
                    $stream = New-Object IO.FileStream($Event.MessageData, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)
                    $writer = New-Object IO.StreamWriter($stream, (New-Object System.Text.UTF8Encoding($false)))
                    try { $writer.WriteLine($eventArgs.Data) } finally { $writer.Dispose() }
                } catch {
                }
            }
        }

        $stdoutHandler = Register-ObjectEvent -InputObject $p -EventName OutputDataReceived -SourceIdentifier $stdoutSourceId -Action $stdoutAction -MessageData $LogFile
        $stderrHandler = Register-ObjectEvent -InputObject $p -EventName ErrorDataReceived -SourceIdentifier $stderrSourceId -Action $stderrAction -MessageData $LogFile

        $p.BeginOutputReadLine()
        $p.BeginErrorReadLine()
        if ($null -ne $stdinSource) {
            $sourceBytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($stdinSource)
            $p.StandardInput.BaseStream.Write($sourceBytes, 0, $sourceBytes.Length)
            $p.StandardInput.BaseStream.Close()
        }

        try {
            while (-not $p.WaitForExit(1000)) {
                if (-not [string]::IsNullOrWhiteSpace($Description)) {
                    $elapsed = [DateTime]::UtcNow - $lastBeat
                    if ($elapsed.TotalSeconds -ge 15) {
                        $totalElapsed = [DateTime]::UtcNow - $startedAt
                        LogProgress ("Still running (" + [int]$totalElapsed.TotalSeconds + "s): " + $Description + "...")
                        $taskDetail = GetTaskDetailMessage $Description $totalElapsed.TotalSeconds
                        if (-not [string]::IsNullOrWhiteSpace($taskDetail)) {
                            LogStatusDetail $taskDetail
                        }
                        $lastBeat = [DateTime]::UtcNow
                    }
                }
            }
            $p.WaitForExit()
        } finally {
            try { $p.CancelOutputRead() } catch {}
            try { $p.CancelErrorRead() } catch {}
            if ($stdoutHandler) { Unregister-Event -SourceIdentifier $stdoutSourceId -ErrorAction SilentlyContinue }
            if ($stderrHandler) { Unregister-Event -SourceIdentifier $stderrSourceId -ErrorAction SilentlyContinue }
            if ($stdoutHandler) { Remove-Job -Id $stdoutHandler.Id -Force -ErrorAction SilentlyContinue }
            if ($stderrHandler) { Remove-Job -Id $stderrHandler.Id -Force -ErrorAction SilentlyContinue }
        }
        if (-not [string]::IsNullOrWhiteSpace($Description)) {
            LogProgress ("Finished: " + $Description + " (exit=" + $p.ExitCode + ")")
        }
        $global:LASTEXITCODE = $p.ExitCode
        return $p.ExitCode
    } catch {
        LogLine ("Process launch failed (" + $Description + "): " + $_.Exception.Message)
        $global:LASTEXITCODE = 1
        return 1
    }
    return 1
}

function IsWindowsStorePython([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    $p = $Path.ToLowerInvariant()
    return ($p -like "*\microsoft\windowsapps\python.exe" -or $p -like "*\microsoft\windowsapps\python3.exe")
}

# The interpreter the main runtime was created from, or "" without a runtime.
function Get-RuntimeBasePython([string]$BasePath) {
    $config = Join-Path $BasePath ".venv\pyvenv.cfg"
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $config -Encoding UTF8 -ErrorAction SilentlyContinue) {
        $parts = $line -split "=", 2
        if ($parts.Count -eq 2) { $values[$parts[0].Trim()] = $parts[1].Trim() }
    }
    if ($values["executable"]) { return $values["executable"] }
    if ($values["home"]) { return (Join-Path $values["home"] "python.exe") }
    return ""
}

function TestPython([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    if (IsWindowsStorePython $Path) { return $false }
    try {
        $out = & $Path --version 2>&1
        return ($LASTEXITCODE -eq 0 -and ($out -match "Python"))
    } catch {
        return $false
    }
}

function GetPythonVersionInfo([string]$Path) {
    $result = [ordered]@{
        Major = 0
        Minor = 0
        Text = ""
    }
    if (-not (TestPython $Path)) { return $result }
    try {
        $out = & $Path -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')" 2>&1
        if ($LASTEXITCODE -ne 0) { return $result }
        $text = [string]($out | Select-Object -First 1)
        if ([string]::IsNullOrWhiteSpace($text)) { return $result }
        $text = $text.Trim()
        if ($text -match "^(\d+)\.(\d+)") {
            $result.Major = [int]$matches[1]
            $result.Minor = [int]$matches[2]
            $result.Text = "$($result.Major).$($result.Minor)"
        }
    } catch {
    }
    return $result
}

function IsSupportedPythonVersion($VersionInfo) {
    if (-not $VersionInfo) { return $false }
    return ($VersionInfo.Major -eq 3 -and $VersionInfo.Minor -ge 11 -and $VersionInfo.Minor -le 12)
}

function TestSupportedPython([string]$Path) {
    if (-not (TestPython $Path)) { return $false }
    return (IsSupportedPythonVersion (GetPythonVersionInfo $Path))
}

function LogUnsupportedPython([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    $info = GetPythonVersionInfo $Path
    if ($info.Text -ne "") {
        LogProgress ("Ignoring unsupported Python " + $info.Text + " at " + $Path + " (need " + $supportedPythonText + ")")
    } else {
        LogProgress ("Ignoring unusable Python at " + $Path)
    }
}

function InstallPythonDirect {
    $pyInstaller = Join-NormalizedWindowsPath $RuntimeBase @("bin", "python-installer.exe")
    if (Test-Path -LiteralPath $bundledPythonInstaller) {
        try {
            LogProgress ("Using bundled Python installer: " + $bundledPythonInstaller)
            Copy-Item -LiteralPath $bundledPythonInstaller -Destination $pyInstaller -Force
        } catch {
            LogLine "Bundled Python installer copy failed"
            return $null
        }
    } else {
        $partial = $pyInstaller + ".partial"
        try {
            LogProgress ("Downloading Python installer: " + $pythonInstallerUrl)
            [void][IO.Directory]::CreateDirectory((Split-Path -Parent $pyInstaller))
            Invoke-StemwerkDownload $pythonInstallerUrl $partial $pythonInstallerFileName | Out-Null
            if (-not (Test-SignedBy $partial "Python Software Foundation")) {
                LogProgress "PYTHON_INSTALLER_SIGNATURE=invalid"
                LogStatusDetail "The downloaded Python installer is not signed by the Python Software Foundation."
                Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
                return $null
            }
            Move-Item -LiteralPath $partial -Destination $pyInstaller -Force -ErrorAction Stop
        } catch {
            LogLine ("Python download failed: " + $_.Exception.Message)
            Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
            return $null
        }
    }
    if (Test-SetupCancelRequested) { return $null }
    LogProgress "Installing Python silently (per-user)"
    RunHidden $pyInstaller @("/quiet","InstallAllUsers=0","Include_test=0","Include_pip=1","PrependPath=0","Shortcuts=0") "Python installer" | Out-Null
    $p11 = Join-NormalizedWindowsPath $localAppData @("Programs", "Python", "Python311", "python.exe")
    if (TestPython $p11) { return $p11 }
    return $null
}

function GetFfprobePathForFfmpeg([string]$FfmpegPath) {
    if ([string]::IsNullOrWhiteSpace($FfmpegPath)) { return "" }
    return Join-Path (Split-Path -Parent $FfmpegPath) "ffprobe.exe"
}

function TestFfmpegPair([string]$FfmpegPath) {
    if ([string]::IsNullOrWhiteSpace($FfmpegPath)) {
        return @{ Status = "missing_ffmpeg"; Reason = "ffmpeg_path_missing"; FfmpegPath = ""; FfprobePath = "" }
    }
    if (-not (Test-Path -LiteralPath $FfmpegPath -PathType Leaf)) {
        return @{ Status = "missing_ffmpeg"; Reason = "ffmpeg_executable_missing"; FfmpegPath = ""; FfprobePath = "" }
    }
    $ffprobePath = GetFfprobePathForFfmpeg $FfmpegPath
    if ([string]::IsNullOrWhiteSpace($ffprobePath) -or -not (Test-Path -LiteralPath $ffprobePath -PathType Leaf)) {
        return @{ Status = "missing_ffmpeg"; Reason = "ffprobe_executable_missing"; FfmpegPath = ""; FfprobePath = "" }
    }
    RunHidden $FfmpegPath @("-version") "Validate FFmpeg executable" | Out-Null
    $ffmpegExit = $LASTEXITCODE
    if ($ffmpegExit -ne 0) {
        return @{ Status = "missing_ffmpeg"; Reason = "ffmpeg_validation_failed"; FfmpegPath = ""; FfprobePath = "" }
    }
    RunHidden $ffprobePath @("-version") "Validate ffprobe executable" | Out-Null
    $ffprobeExit = $LASTEXITCODE
    if ($ffprobeExit -ne 0) {
        return @{ Status = "missing_ffmpeg"; Reason = "ffprobe_validation_failed"; FfmpegPath = ""; FfprobePath = "" }
    }
    return @{ Status = "ok"; Reason = "ffmpeg_pair_valid"; FfmpegPath = $FfmpegPath; FfprobePath = $ffprobePath }
}

function TestFfmpegArchive([string]$ArchivePath) {
    if ([string]::IsNullOrWhiteSpace($ArchivePath) -or -not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { return $false }
    try {
        if ((Get-Item -LiteralPath $ArchivePath).Length -lt 1MB) { return $false }
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
        $archive = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
        try {
            $names = @($archive.Entries | ForEach-Object { $_.FullName.ToLowerInvariant().Replace("\", "/") })
            $hasFfmpeg = @($names | Where-Object { $_ -like "*/bin/ffmpeg.exe" }).Count -gt 0
            $hasFfprobe = @($names | Where-Object { $_ -like "*/bin/ffprobe.exe" }).Count -gt 0
            return ($hasFfmpeg -and $hasFfprobe)
        } finally {
            $archive.Dispose()
        }
    } catch {
        return $false
    }
}

function GetFfmpegDownloadFailure([System.Exception]$Exception) {
    $failureClass = "unknown"
    $httpStatus = 0
    if ($Exception -is [System.Net.WebException]) {
        switch ([string]$Exception.Status) {
            "NameResolutionFailure" { $failureClass = "dns" }
            "ProxyNameResolutionFailure" { $failureClass = "proxy" }
            "TrustFailure" { $failureClass = "tls" }
            "SecureChannelFailure" { $failureClass = "tls" }
            "Timeout" { $failureClass = "timeout" }
            "ConnectionClosed" { $failureClass = "connection_reset" }
            "ReceiveFailure" { $failureClass = "connection_reset" }
            "SendFailure" { $failureClass = "connection_reset" }
            "ProtocolError" { $failureClass = "http_status" }
        }
        if ($Exception.Response -and $Exception.Response.StatusCode) {
            $httpStatus = [int]$Exception.Response.StatusCode
        }
    } elseif ($Exception.GetType().FullName -like "*HttpRequestException*") {
        $failureClass = "connection_reset"
        if ($Exception.StatusCode) { $httpStatus = [int]$Exception.StatusCode }
    }
    $retryable = $failureClass -in @("dns", "timeout", "connection_reset", "partial_download", "unknown")
    if ($failureClass -eq "http_status" -and ($httpStatus -eq 408 -or $httpStatus -eq 429 -or $httpStatus -ge 500)) {
        $retryable = $true
    }
    return @{ Class = $failureClass; HttpStatus = $httpStatus; Retryable = $retryable; ErrorType = $Exception.GetType().FullName; HResult = $Exception.HResult }
}

function Get-Sha256Hex([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try {
        return ([BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function DownloadFfmpegArchive([string]$Url, [string]$TargetPath, [string]$Sha256 = "") {
    $maxAttempts = 3
    $partialPath = $TargetPath + ".partial"
    for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
        Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
        LogProgress ("FFMPEG_DOWNLOAD_ATTEMPT=" + $attempt + "/" + $maxAttempts)
        try {
            $httpStatus = Invoke-StemwerkDownload $Url $partialPath (Split-Path -Leaf $TargetPath) -TimeoutSec 120 -MaximumRedirection 5
            LogProgress ("FFMPEG_DOWNLOAD_HTTP_STATUS=" + $httpStatus)
            if (-not (Test-Path -LiteralPath $partialPath -PathType Leaf) -or (Get-Item -LiteralPath $partialPath).Length -lt 1MB) {
                LogProgress "FFMPEG_DOWNLOAD_FAILURE_CLASS=partial_download"
                if ($attempt -lt $maxAttempts) { Start-Sleep -Seconds $attempt; continue }
                return $false
            }
            LogProgress ("FFMPEG_DOWNLOAD_BYTES=" + (Get-Item -LiteralPath $partialPath).Length)
            if ($Sha256 -and (Get-Sha256Hex $partialPath) -ne $Sha256) {
                LogProgress "FFMPEG_DOWNLOAD_FAILURE_CLASS=checksum_mismatch"
                Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
                return $false
            }
            if (-not (TestFfmpegArchive $partialPath)) {
                LogProgress "FFMPEG_DOWNLOAD_FAILURE_CLASS=archive_invalid"
                Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
                return $false
            }
            Move-Item -LiteralPath $partialPath -Destination $TargetPath -Force
            LogProgress "FFMPEG_DOWNLOAD_STATUS=ok"
            return $true
        } catch {
            if ($_.Exception -is [OperationCanceledException]) {
                LogProgress "FFMPEG_DOWNLOAD_STATUS=cancelled"
                Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
                return $false
            }
            $failure = GetFfmpegDownloadFailure $_.Exception
            LogProgress ("FFMPEG_DOWNLOAD_FAILURE_CLASS=" + $failure.Class)
            LogProgress ("FFMPEG_DOWNLOAD_HTTP_STATUS=" + $failure.HttpStatus)
            LogLine ("FFmpeg download diagnostic: error_type=" + $failure.ErrorType + " hresult=" + $failure.HResult)
            Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
            if (-not $failure.Retryable -or $attempt -ge $maxAttempts) { return $false }
            Start-Sleep -Seconds $attempt
        }
    }
    return $false
}

function InstallFfmpegDirect {
    $zipPath = Join-NormalizedWindowsPath $RuntimeBase @("ffmpeg", "ffmpeg.zip")
    if ($bundledRuntimeMode -and (Test-Path -LiteralPath $bundledFfmpegZip)) {
        $script:FfmpegSource = "bundled"
        try {
            LogStatusDetail "Installing bundled FFmpeg..."
            LogProgress "FFMPEG_SOURCE=bundled"
            LogProgress ("Using bundled FFmpeg archive: " + $bundledFfmpegZip)
            Copy-Item -LiteralPath $bundledFfmpegZip -Destination $zipPath -Force
        } catch {
            LogLine "Bundled FFmpeg archive copy failed"
            return $null
        }
        if (-not (TestFfmpegArchive $zipPath)) {
            LogProgress "FFMPEG_DOWNLOAD_FAILURE_CLASS=archive_invalid"
            LogLine "Bundled FFmpeg archive validation failed"
            return $null
        }
    } elseif ($bundledRuntimeMode) {
        $script:FfmpegSource = "bundled_missing"
        LogLine "Bundled runtime mode requires the current bundled FFmpeg archive; online fallback is disabled."
        return $null
    } else {
        $script:FfmpegSource = "download"
        LogStatusDetail "Downloading FFmpeg..."
        LogProgress "FFMPEG_SOURCE=download"
        LogProgress ("Downloading FFmpeg (gyan.dev build): " + $ffmpegArchiveUrl)
        $downloaded = DownloadFfmpegArchive $ffmpegArchiveUrl $zipPath $ffmpegArchiveSha256
        if (-not $downloaded -and -not (Test-SetupCancelRequested)) {
            LogProgress ("Downloading FFmpeg from the second address: " + $ffmpegFallbackUrl)
            $downloaded = DownloadFfmpegArchive $ffmpegFallbackUrl $zipPath
        }
        if (-not $downloaded) {
            LogLine "FFmpeg download failed"
            return $null
        }
    }
    if (Test-Path -LiteralPath $zipPath) {
        $zipSize = (Get-Item -LiteralPath $zipPath).Length
        $zipMb = [Math]::Round($zipSize / 1MB, 1)
        if ($script:FfmpegSource -eq "bundled") {
            LogProgress ("Bundled FFmpeg archive ready: " + $zipMb + " MB")
        } else {
            LogProgress ("Downloaded FFmpeg archive: " + $zipMb + " MB")
        }
    }
    try {
        if ($script:FfmpegSource -eq "bundled") {
            LogStatusDetail "Extracting bundled FFmpeg..."
            LogProgress "Extracting bundled FFmpeg archive (this can take a moment)"
        } else {
            LogStatusDetail "Extracting FFmpeg..."
            LogProgress "Extracting FFmpeg archive (this can take a moment)"
        }
        $ffmpegRoot = Join-NormalizedWindowsPath $RuntimeBase @("ffmpeg")
        if ($ffmpegRoot -match '[\[\]]') {
            # Expand-Archive cannot write into a folder with [ ] in its path.
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $archive = [IO.Compression.ZipFile]::OpenRead($zipPath)
            try {
                foreach ($entry in $archive.Entries) {
                    if (-not $entry.Name) { continue }
                    $target = [IO.Path]::GetFullPath([IO.Path]::Combine($ffmpegRoot, $entry.FullName))
                    if (-not $target.StartsWith($ffmpegRoot + "\", [StringComparison]::OrdinalIgnoreCase)) { throw "unsafe archive entry" }
                    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
                    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
                }
            } finally {
                $archive.Dispose()
            }
        } else {
            Expand-Archive -LiteralPath $zipPath -DestinationPath $ffmpegRoot -Force
        }
    } catch {
        LogProgress "FFMPEG_DOWNLOAD_FAILURE_CLASS=extraction_failed"
        LogLine "FFmpeg extract failed"
        return $null
    }
    LogProgress "Searching extracted files for ffmpeg.exe and ffprobe.exe"
    $ff = Get-ChildItem -LiteralPath (Join-NormalizedWindowsPath $RuntimeBase @("ffmpeg")) -Filter "ffmpeg.exe" -Recurse | Select-Object -First 1
    if (-not $ff) {
        $script:FfmpegValidationReason = "ffmpeg_executable_missing"
        LogProgress "FFMPEG_DOWNLOAD_FAILURE_CLASS=binary_missing"
        LogLine "FFmpeg binary not found after extract"
        return $null
    }
    $pair = TestFfmpegPair $ff.FullName
    if ($pair.Status -eq "ok") {
        $script:FfmpegValidated = $true
        $script:FfmpegValidationReason = "ffmpeg_pair_valid"
        $script:FfprobePath = [string]$pair.FfprobePath
        return [string]$pair.FfmpegPath
    }
    $script:FfmpegValidationReason = [string]$pair.Reason
    $failureClass = if ($pair.Reason -eq "ffmpeg_executable_missing" -or $pair.Reason -eq "ffprobe_executable_missing") {
        "binary_missing"
    } else {
        "binary_execution_failed"
    }
    LogProgress ("FFMPEG_DOWNLOAD_FAILURE_CLASS=" + $failureClass)
    LogLine ("FFmpeg pair validation failed after extract: " + $pair.Reason)
    return $null
}

function ResolveWindowsFfmpegPath([switch]$AllowInstall) {
    $ffmpegCandidates = @(
        (Join-NormalizedWindowsPath $RuntimeBase @("bin", "ffmpeg.exe")),
        (Join-NormalizedWindowsPath $RuntimeBase @("ffmpeg", "bin", "ffmpeg.exe")),
        (Join-NormalizedWindowsPath $localAppData @("Programs", "ffmpeg", "bin", "ffmpeg.exe")),
        (Join-NormalizedWindowsPath $localAppData @("ffmpeg", "bin", "ffmpeg.exe")),
        "C:\ffmpeg\bin\ffmpeg.exe",
        (Join-NormalizedWindowsPath $programFiles @("FFmpeg", "bin", "ffmpeg.exe")),
        (Join-NormalizedWindowsPath $programFiles @("ffmpeg", "bin", "ffmpeg.exe")),
        (Join-NormalizedWindowsPath $programFilesX86 @("FFmpeg", "bin", "ffmpeg.exe"))
    )

    foreach ($p in $ffmpegCandidates) {
        if ($p -and (Test-Path -LiteralPath $p)) {
            if (IsFfmpegShim $p) {
                LogProgress ("Ignoring shim FFmpeg path: " + $p)
            } else {
                $pair = TestFfmpegPair $p
                if ($pair.Status -eq "ok") {
                    $script:FfmpegValidated = $true
                    $script:FfmpegValidationReason = "ffmpeg_pair_valid"
                    $script:FfprobePath = [string]$pair.FfprobePath
                    return [string]$pair.FfmpegPath
                }
                LogProgress ("Ignoring invalid FFmpeg pair: " + $p + " reason=" + $pair.Reason)
            }
        }
    }

    $runtimeFfmpegRoot = Join-NormalizedWindowsPath $RuntimeBase @("ffmpeg")
    if (Test-Path -LiteralPath $runtimeFfmpegRoot) {
        try {
            $runtimeFfmpegCandidates = @(Get-ChildItem -LiteralPath $runtimeFfmpegRoot -Filter "ffmpeg.exe" -Recurse -ErrorAction SilentlyContinue)
            foreach ($runtimeFfmpeg in $runtimeFfmpegCandidates) {
                if (-not $runtimeFfmpeg -or -not $runtimeFfmpeg.FullName) { continue }
                if (IsFfmpegShim $runtimeFfmpeg.FullName) {
                    LogProgress ("Ignoring shim FFmpeg path: " + $runtimeFfmpeg.FullName)
                    continue
                }
                $pair = TestFfmpegPair $runtimeFfmpeg.FullName
                if ($pair.Status -eq "ok") {
                    $script:FfmpegValidated = $true
                    $script:FfmpegValidationReason = "ffmpeg_pair_valid"
                    $script:FfprobePath = [string]$pair.FfprobePath
                    return [string]$pair.FfmpegPath
                }
                LogProgress ("Ignoring invalid runtime FFmpeg pair: " + $runtimeFfmpeg.FullName + " reason=" + $pair.Reason)
            }
        } catch {
        }
    }

    $pathFfmpegCandidates = @(Get-Command ffmpeg -All -ErrorAction SilentlyContinue)
    foreach ($cmd in $pathFfmpegCandidates) {
        if (-not $cmd -or -not $cmd.Source) { continue }
        if (IsFfmpegShim $cmd.Source) {
            LogProgress ("Ignoring shim FFmpeg path: " + $cmd.Source)
            continue
        }
        $pair = TestFfmpegPair $cmd.Source
        if ($pair.Status -eq "ok") {
            $script:FfmpegValidated = $true
            $script:FfmpegValidationReason = "ffmpeg_pair_valid"
            $script:FfprobePath = [string]$pair.FfprobePath
            return [string]$pair.FfmpegPath
        }
        LogProgress ("Ignoring invalid PATH FFmpeg pair: " + $cmd.Source + " reason=" + $pair.Reason)
    }

    if ($AllowInstall) {
        LogProgress "FFmpeg not found; preparing install"
        $installedFfmpeg = InstallFfmpegDirect
        if ($installedFfmpeg -and (Test-Path -LiteralPath $installedFfmpeg) -and -not (IsFfmpegShim $installedFfmpeg)) {
            return $installedFfmpeg
        }
        if ($installedFfmpeg) {
            LogProgress ("FFmpeg path missing after install: " + $installedFfmpeg)
        }
    }

    return $null
}

function InvokeWithResolvedFfmpegEnvironment([string]$FfmpegPath, [scriptblock]$Action) {
    if ([string]::IsNullOrWhiteSpace($FfmpegPath)) {
        return (& $Action)
    }

    $ffmpegDir = Split-Path -Parent $FfmpegPath
    $previousStemwerkFfmpeg = $env:STEMWERK_FFMPEG_PATH
    $previousFfmpeg = $env:FFMPEG_PATH
    $previousImageio = $env:IMAGEIO_FFMPEG_EXE
    $previousPath = $env:PATH

    try {
        $env:STEMWERK_FFMPEG_PATH = $FfmpegPath
        $env:FFMPEG_PATH = $FfmpegPath
        $env:IMAGEIO_FFMPEG_EXE = $FfmpegPath
        if (-not [string]::IsNullOrWhiteSpace($ffmpegDir)) {
            $pathParts = @()
            if (-not [string]::IsNullOrWhiteSpace($env:PATH)) {
                $pathParts = @($env:PATH -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
            }
            $alreadyPresent = $false
            foreach ($part in $pathParts) {
                if ($part.TrimEnd('\') -ieq $ffmpegDir.TrimEnd('\')) {
                    $alreadyPresent = $true
                    break
                }
            }
            if (-not $alreadyPresent) {
                $env:PATH = $ffmpegDir + ";" + $env:PATH
            }
        }
        return (& $Action)
    } finally {
        $env:STEMWERK_FFMPEG_PATH = $previousStemwerkFfmpeg
        $env:FFMPEG_PATH = $previousFfmpeg
        $env:IMAGEIO_FFMPEG_EXE = $previousImageio
        $env:PATH = $previousPath
    }
}

function IsFfmpegShim([string]$Path) {
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    $p = $Path.ToLowerInvariant().Trim().Trim('"').Trim("'").Replace("/", "\")
    # WindowsApps App Execution Alias stubs are non-functional without a Store
    # install and can prompt the Store when invoked directly, so they stay
    # rejected by path alone. The WinGet per-executable "Links" shims and the
    # underlying "Packages" install directories are ordinary, directly
    # runnable files -- whether a given one actually works is decided by the
    # real -version probe in TestFfmpegPair, not by where it lives on disk.
    if ($p.Contains("\windowsapps\ffmpeg")) { return $true }
    return $false
}

function ResolveCoreInstallTarget([string]$Extra) {
    $result = [ordered]@{ Target = $null; Description = ""; SupportsExtras = $false }

    if ($env:STEMWERK_CORE_PATH) {
        $candidate = $env:STEMWERK_CORE_PATH
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            if (TestCoreSourceBundle $candidate) {
                $result.Target = $candidate
                $result.Description = "STEMWERK_CORE_PATH source"
                $result.SupportsExtras = $true
                return $result
            }
            LogLine "STEMWERK_CORE_PATH is set but incomplete: $candidate"
            LogLine "Required: pyproject.toml, src\\stemwerk_core\\__init__.py, src\\stemwerk_core\\separator.py"
        } else {
            LogLine "STEMWERK_CORE_PATH is set but missing: $candidate"
        }
    }

    $bundleDir = $env:STEMWERK_CORE_BUNDLE_DIR
    if (-not $bundleDir -or $bundleDir -eq "") { $bundleDir = $bundledCoreDir }
    if ($bundleDir -and (Test-Path -LiteralPath $bundleDir)) {
        if (TestCoreSourceBundle $bundleDir) {
            $result.Target = $bundleDir
            $result.Description = "bundled source"
            $result.SupportsExtras = $true
            return $result
        }
        LogLine "Bundled stemwerk-core source is incomplete: $bundleDir"
        LogLine "Required: pyproject.toml, src\\stemwerk_core\\__init__.py, src\\stemwerk_core\\separator.py"
    }

    return $result
}

function HasBundledWheels {
    if ([string]::IsNullOrWhiteSpace($bundledWheelsDir)) { return $false }
    if (-not (Test-Path -LiteralPath $bundledWheelsDir)) { return $false }
    $wheel = Get-ChildItem -LiteralPath $bundledWheelsDir -Filter "*.whl" -Recurse | Select-Object -First 1
    return ($null -ne $wheel)
}

function HasBundledDrumsepWheels {
    if ([string]::IsNullOrWhiteSpace($bundledDrumsepWheelsDir)) { return $false }
    if (-not (Test-Path -LiteralPath $bundledDrumsepWheelsDir)) { return $false }
    $wheel = Get-ChildItem -LiteralPath $bundledDrumsepWheelsDir -Filter "*.whl" -Recurse | Select-Object -First 1
    return ($null -ne $wheel)
}

function GetPipOfflineArgsForDirs([string[]]$FindLinksDirs) {
    $args = @()
    $existing = @()
    foreach ($dir in $FindLinksDirs) {
        if (-not [string]::IsNullOrWhiteSpace($dir) -and (Test-Path -LiteralPath $dir)) {
            $existing += $dir
        }
    }
    if ($existing.Count -eq 0) {
        return $args
    }
    $args += "--no-index"
    foreach ($dir in $existing) {
        $args += @("--find-links", $dir)
    }
    return $args
}

function GetPipOfflineArgs {
    return (GetPipOfflineArgsForDirs @($bundledWheelsDir))
}

function InstallWithPip([string]$PythonPath, [string[]]$InstallArgs, [string]$Description) {
    $args = @("-m", "pip", "install")
    $args += GetPipOfflineArgs
    $args += $InstallArgs
    RunHidden $PythonPath $args $Description | Out-Null
}

function InstallWithPipOfflineSources([string]$PythonPath, [string[]]$InstallArgs, [string]$Description, [string[]]$FindLinksDirs) {
    $args = @("-m", "pip", "install")
    $args += GetPipOfflineArgsForDirs $FindLinksDirs
    $args += $InstallArgs
    RunHidden $PythonPath $args $Description | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function InstallWithPipAllowOnlineFallback([string]$PythonPath, [string[]]$InstallArgs, [string]$Description) {
    InstallWithPip $PythonPath $InstallArgs $Description
    if ($LASTEXITCODE -eq 0) {
        return $true
    }

    if (-not (HasBundledWheels)) {
        return $false
    }

    $label = if (-not [string]::IsNullOrWhiteSpace($Description)) { $Description } else { "pip install" }
    LogProgress ($label + " failed with bundled wheels; retrying online")
    $args = @("-m", "pip", "install")
    $args += $InstallArgs
    RunHidden $PythonPath $args ($label + " (online fallback)") | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function SetDrumsepOfflinePayloadState([string]$Status, [string]$Reason, [string]$ModelSource = "", [string]$WheelSource = "") {
    $script:DrumsepOfflinePayloadStatus = $Status
    $script:DrumsepOfflinePayloadReason = $Reason
    if (-not [string]::IsNullOrWhiteSpace($ModelSource)) { $script:DrumsepModelSource = $ModelSource }
    if (-not [string]::IsNullOrWhiteSpace($WheelSource)) { $script:DrumsepRuntimeWheelSource = $WheelSource }
}

function TestBundledDrumsepModelsAvailable {
    foreach ($name in @($drumsepModelFileName, $drumsepModelYamlName)) {
        if (-not (Test-Path -LiteralPath (Join-Path $bundledDrumsepModelsDir $name))) {
            return $false
        }
    }
    return $true
}

function CopyBundledDrumsepAssets([string]$ModelDir) {
    if (-not (TestBundledDrumsepModelsAvailable)) {
        SetDrumsepOfflinePayloadState "missing" "missing_bundled_drumsep_models"
        LogLine "Offline installer is missing bundled DrumSep model assets."
        return $false
    }
    try {
        New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
        foreach ($name in @($drumsepModelFileName, $drumsepModelYamlName)) {
            $src = Join-Path $bundledDrumsepModelsDir $name
            $dest = Join-Path $ModelDir $name
            Copy-Item -LiteralPath $src -Destination $dest -Force
        }
        SetDrumsepOfflinePayloadState "ok" "bundled" "bundled" $script:DrumsepRuntimeWheelSource
        return $true
    } catch {
        SetDrumsepOfflinePayloadState "missing" "bundled_model_copy_failed"
        LogLine ("Bundled DrumSep model copy failed: " + $_.Exception.Message)
        return $false
    }
}

function InstallBundledDrumsepPackages([string]$PythonPath, [string[]]$InstallArgs, [string]$Description) {
    if (-not (HasBundledDrumsepWheels)) {
        SetDrumsepOfflinePayloadState "missing" "missing_bundled_drumsep_wheels" "" "missing"
        LogLine "Offline installer is missing bundled DrumSep wheel payload."
        return $false
    }
    SetDrumsepOfflinePayloadState "ok" "bundled" $script:DrumsepModelSource "bundled"
    return (InstallWithPipOfflineSources $PythonPath $InstallArgs $Description @($bundledWheelsDir, $bundledDrumsepWheelsDir))
}

function TestCudaBackendAlreadyHealthy([string]$PythonPath) {
    # A stale/incompatible CUDA torch build (e.g. a 2.3.1.1-era cu121 install on
    # a Blackwell GPU) must never short-circuit the reinstall below, so this
    # checks the EXACT pinned version/build tag in addition to a real kernel
    # launch -- torch.cuda.is_available() alone would also pass for a stale
    # but still-functional cu121 install on non-Blackwell hardware.
    if ([string]::IsNullOrWhiteSpace($PythonPath) -or -not (Test-Path -LiteralPath $PythonPath)) { return $false }
    $code = @'
import os
import sys
try:
    import torch
    import torchvision
except Exception:
    sys.exit(1)

def split_version(value):
    text = str(value or "")
    core, sep, build = text.partition("+")
    return core, (build.lower() if sep else "")

torch_core, torch_build = split_version(getattr(torch, "__version__", ""))
vision_core, vision_build = split_version(getattr(torchvision, "__version__", ""))
expected_torch = os.environ.get("STEMWERK_CUDA_CHECK_TORCH", "")
expected_vision = os.environ.get("STEMWERK_CUDA_CHECK_VISION", "")
expected_tag = os.environ.get("STEMWERK_CUDA_CHECK_TAG", "")
if torch_core != expected_torch or torch_build != expected_tag:
    sys.exit(1)
if vision_core != expected_vision or vision_build != expected_tag:
    sys.exit(1)
if not bool(torch.cuda.is_available()) or int(torch.cuda.device_count()) <= 0:
    sys.exit(1)
try:
    tensor = torch.ones((1, 1, 8, 8), dtype=torch.float32, device="cuda:0")
    weight = torch.ones((1, 1, 3, 3), dtype=torch.float32, device="cuda:0")
    out = torch.nn.functional.conv2d(tensor, weight)
    torch.cuda.synchronize()
    _ = float(out.detach().cpu().sum().item())
except Exception:
    sys.exit(1)
sys.exit(0)
'@
    $previousTorch = $env:STEMWERK_CUDA_CHECK_TORCH
    $previousVision = $env:STEMWERK_CUDA_CHECK_VISION
    $previousTag = $env:STEMWERK_CUDA_CHECK_TAG
    try {
        $env:STEMWERK_CUDA_CHECK_TORCH = $torchCudaVersion
        $env:STEMWERK_CUDA_CHECK_VISION = $torchVisionCudaVersion
        $env:STEMWERK_CUDA_CHECK_TAG = $torchCudaTag
        RunHidden $PythonPath @("-c", $code) "Check existing CUDA runtime" | Out-Null
    } finally {
        $env:STEMWERK_CUDA_CHECK_TORCH = $previousTorch
        $env:STEMWERK_CUDA_CHECK_VISION = $previousVision
        $env:STEMWERK_CUDA_CHECK_TAG = $previousTag
    }
    return ($LASTEXITCODE -eq 0)
}

function InstallBackendRuntime([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }
    if ([string]::IsNullOrWhiteSpace($BackendName) -or $BackendName -eq "cpu") { return $true }

    if ($BackendName -eq "cuda") {
        if (TestCudaBackendAlreadyHealthy $PythonPath) {
            LogProgress "Existing CUDA runtime already matches the required torch build; skipping reinstall"
            return $true
        }
        LogProgress "Installing PyTorch CUDA runtime"
        $torchCudaReq = "torch==$torchCudaVersion$torchCudaSuffix"
        $torchVisionCudaReq = "torchvision==$torchVisionCudaVersion$torchCudaSuffix"
        $torchAudioCudaReq = "torchaudio==$torchAudioCudaVersion$torchCudaSuffix"
        $installArgs = @(
            "--upgrade","--force-reinstall",
            "--index-url",$pytorchCudaIndex,
            "-c",$baseConstraints,
            "-c",$cudaConstraints,
            "numpy<2",
            $torchCudaReq,
            $torchVisionCudaReq,
            $torchAudioCudaReq
        )
        # Offline bundle mode cannot satisfy CUDA index installs unless explicit wheels are bundled.
        if (HasBundledWheels) {
            $installArgs = @(
                "--upgrade","--force-reinstall",
                "-c",$baseConstraints,
                "-c",$cudaConstraints,
                "numpy<2",
                $torchCudaReq,
                $torchVisionCudaReq,
                $torchAudioCudaReq
            )
        }
        InstallWithPip $PythonPath $installArgs "Install PyTorch CUDA runtime"
        return ($LASTEXITCODE -eq 0)
    }

    if ($BackendName -eq "directml") {
        LogProgress "Installing DirectML runtime packages"
        InstallWithPip $PythonPath @(
            "--upgrade",
            "-c",$baseConstraints,
            "-c",$directmlConstraints,
            "numpy<2",
            "torch==$torchVersion",
            "torchvision==$torchVisionVersion",
            "torch-directml==$torchDirectMlVersion",
            "onnxruntime-directml==$onnxRuntimeDirectMlVersion"
        ) "Install DirectML runtime"
        return ($LASTEXITCODE -eq 0)
    }

    return $false
}

function VerifyBackendRuntime([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }
    if ([string]::IsNullOrWhiteSpace($BackendName) -or $BackendName -eq "cpu") { return $true }

    if ($BackendName -eq "cuda") {
        # torch.cuda.is_available()/device_count() only prove the driver is visible; a
        # cu121-era build on a Blackwell (sm_120) GPU still reports both as healthy and
        # then fails at real inference with "no kernel image is available for execution
        # on the device". Launch a real conv2d kernel here so a stale/incompatible CUDA
        # runtime cannot be declared ready.
        $code = @'
import sys
import torch
avail = bool(torch.cuda.is_available())
count = int(torch.cuda.device_count()) if avail else 0
ver = getattr(torch.version, "cuda", None)
kernel_ok = False
kernel_error = ""
if avail and count > 0:
    try:
        tensor = torch.ones((1, 1, 8, 8), dtype=torch.float32, device="cuda:0")
        weight = torch.ones((1, 1, 3, 3), dtype=torch.float32, device="cuda:0")
        out = torch.nn.functional.conv2d(tensor, weight)
        torch.cuda.synchronize()
        _ = float(out.detach().cpu().sum().item())
        kernel_ok = True
    except Exception as exc:
        kernel_error = f"{type(exc).__name__}:{exc}"
print(f"STEMWERK_CUDA_CHECK avail={avail} count={count} version={ver} kernel_ok={kernel_ok} kernel_error={kernel_error}")
sys.exit(0 if (avail and count > 0 and ver and kernel_ok) else 1)
'@
        RunHidden $PythonPath @("-c", $code) "Verify CUDA runtime" | Out-Null
        return ($LASTEXITCODE -eq 0)
    }

    if ($BackendName -eq "directml") {
        $code = 'import sys, torch, torch_directml, onnxruntime as ort; count=int(torch_directml.device_count()); providers=ort.get_available_providers() or []; has_dml="DmlExecutionProvider" in providers; print(f"STEMWERK_DIRECTML_CHECK count={count} torch={getattr(torch, ''__version__'', '''')} has_dml={has_dml} providers={providers}"); sys.exit(0 if (count > 0 and has_dml) else 1)'
        RunHidden $PythonPath @("-c", $code) "Verify DirectML runtime" | Out-Null
        return ($LASTEXITCODE -eq 0)
    }

    return $false
}

function GetAudioConstraints([string]$BackendName) {
    $args = @("-c", $baseConstraints)
    if ($BackendName -eq "directml") {
        $args += @("-c", $directmlConstraints)
    }
    return $args
}

function GetOnnxRuntimePackage([string]$BackendName) {
    if ($BackendName -eq "directml") {
        return "onnxruntime-directml==$onnxRuntimeDirectMlVersion"
    }
    return "onnxruntime"
}

function GetAudioRuntimeDependencyList([string]$BackendName) {
    $deps = @(
        "beartype>=0.18.5,<0.19.0",
        "diffq-fixed>=0.2",
        "einops>=0.7",
        "librosa==0.11.0",
        "ml_collections",
        "numpy<2",
        "onnx>=1.14",
        "onnx2torch>=1.5",
        "pydub>=0.25",
        "pyyaml",
        "requests>=2",
        "resampy>=0.4",
        "rotary-embedding-torch>=0.6.1,<0.7.0",
        "scipy>=1.13.0,<2.0.0",
        "six>=1.16",
        "tqdm",
        "soundfile>=0.12.1"
    )

    if ($BackendName -eq "directml") {
        $deps += @("torch==$torchVersion", "torchvision==$torchVisionVersion", "torch-directml==$torchDirectMlVersion", "onnxruntime-directml==$onnxRuntimeDirectMlVersion")
    } elseif ($BackendName -eq "cuda") {
        $deps += @("torch==$torchCudaVersion$torchCudaSuffix", "torchvision==$torchVisionCudaVersion$torchCudaSuffix", "onnxruntime")
    } else {
        $deps += @("torch==$torchVersion", "torchvision==$torchVisionVersion", "onnxruntime")
    }
    return $deps
}

function GetMatchedTorchaudioContract([string]$BackendName) {
    if ($BackendName -eq "cuda") {
        return @{
            Requirement = "torchaudio==$torchAudioCudaVersion$torchCudaSuffix"
            Index = $pytorchCudaIndex
            Backend = "cuda"
        }
    }
    return @{
        Requirement = "torchaudio==$torchAudioVersion+cpu"
        Index = $pytorchCpuIndex
        Backend = if ($BackendName -eq "directml") { "directml" } else { "cpu" }
    }
}

function TestMainTorchAudioRuntime([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath) -or -not (Test-Path -LiteralPath $PythonPath)) {
        return @{ Status = "repair_required"; Reason = "python_missing" }
    }
    $contract = GetMatchedTorchaudioContract $BackendName
    $probeResultPath = Join-Path $RuntimeBase "state\torch_audio_probe.txt"
    Remove-Item -LiteralPath $probeResultPath -Force -ErrorAction SilentlyContinue
    $probeCode = @'
import os
from pathlib import Path

result_path = Path(os.environ["STEMWERK_TORCHAUDIO_RESULT"])
backend = os.environ.get("STEMWERK_TORCHAUDIO_BACKEND", "cpu")
expected = os.environ.get("STEMWERK_TORCHAUDIO_VERSION", "2.4.1")
expected_torchvision = os.environ.get("STEMWERK_TORCHVISION_VERSION", "")
expected_cuda_tag = os.environ.get("STEMWERK_TORCHAUDIO_CUDA_TAG", "").lower()
errors = []
try:
    import torch
except Exception:
    errors.append("torch_import_failed")
    torch = None
try:
    import torchaudio
except Exception:
    errors.append("torchaudio_missing")
    torchaudio = None
try:
    import torchvision
except Exception:
    errors.append("torchvision_missing")
    torchvision = None

def split_version(value):
    text = str(value or "")
    core, sep, build = text.partition("+")
    return core, (build.lower() if sep else "")

if torch is not None and torchaudio is not None:
    torch_core, torch_build = split_version(getattr(torch, "__version__", ""))
    audio_core, audio_build = split_version(getattr(torchaudio, "__version__", ""))
    if torch_core != expected:
        errors.append("torch_version_unsupported")
    elif audio_core != expected or torch_core != audio_core:
        errors.append("torchaudio_version_mismatch")
    if backend == "cuda":
        if not expected_cuda_tag:
            errors.append("cuda_contract_missing")
        if torch_build != expected_cuda_tag or audio_build != expected_cuda_tag:
            errors.append("torchaudio_backend_mismatch")
    else:
        allowed_torch_builds = ("", "cpu") if backend == "directml" else ("cpu",)
        if torch_build not in allowed_torch_builds or audio_build != "cpu":
            errors.append("torchaudio_backend_mismatch")

if torchvision is not None:
    vision_core, vision_build = split_version(getattr(torchvision, "__version__", ""))
    if not expected_torchvision or vision_core != expected_torchvision:
        errors.append("torchvision_version_mismatch")
    if backend == "cuda" and vision_build != expected_cuda_tag:
        errors.append("torchvision_backend_mismatch")

if errors:
    result_path.write_text("repair_required|" + errors[0], encoding="utf-8")
else:
    result_path.write_text("ok|torch_torchaudio_compatible", encoding="utf-8")
'@
    $previousResult = $env:STEMWERK_TORCHAUDIO_RESULT
    $previousBackend = $env:STEMWERK_TORCHAUDIO_BACKEND
    $previousVersion = $env:STEMWERK_TORCHAUDIO_VERSION
    $previousTorchVisionVersion = $env:STEMWERK_TORCHVISION_VERSION
    $previousCudaTag = $env:STEMWERK_TORCHAUDIO_CUDA_TAG
    try {
        $env:STEMWERK_TORCHAUDIO_RESULT = $probeResultPath
        $env:STEMWERK_TORCHAUDIO_BACKEND = [string]$contract.Backend
        $env:STEMWERK_TORCHAUDIO_VERSION = if ($BackendName -eq "cuda") { $torchAudioCudaVersion } else { $torchAudioVersion }
        $env:STEMWERK_TORCHVISION_VERSION = if ($BackendName -eq "cuda") { $torchVisionCudaVersion } else { $torchVisionVersion }
        $env:STEMWERK_TORCHAUDIO_CUDA_TAG = $torchCudaTag
        RunHidden $PythonPath @("-c", $probeCode) "Verify matched Torch/torchaudio runtime" | Out-Null
    } finally {
        $env:STEMWERK_TORCHAUDIO_RESULT = $previousResult
        $env:STEMWERK_TORCHAUDIO_BACKEND = $previousBackend
        $env:STEMWERK_TORCHAUDIO_VERSION = $previousVersion
        $env:STEMWERK_TORCHVISION_VERSION = $previousTorchVisionVersion
        $env:STEMWERK_TORCHAUDIO_CUDA_TAG = $previousCudaTag
    }
    $probeText = ""
    if (Test-Path -LiteralPath $probeResultPath) {
        $probeText = ([string](Get-Content -LiteralPath $probeResultPath -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -First 1)).Trim()
    }
    $parts = $probeText.Split('|', 2)
    if ($LASTEXITCODE -eq 0 -and $parts.Count -eq 2 -and $parts[0] -eq "ok") {
        return @{ Status = "ok"; Reason = $parts[1] }
    }
    $reason = if ($parts.Count -eq 2 -and $parts[1]) { $parts[1] } else { "torchaudio_probe_failed" }
    return @{ Status = "repair_required"; Reason = $reason }
}

function EnsureMatchedTorchaudioRuntime([string]$PythonPath, [string]$BackendName) {
    $probe = TestMainTorchAudioRuntime $PythonPath $BackendName
    if ($probe.Status -eq "ok") {
        $script:torchAudioOk = $true
        return $true
    }
    if ($probe.Reason -eq "torch_import_failed" -or $probe.Reason -eq "torch_version_unsupported" -or $probe.Reason -eq "python_missing") {
        LogLine ("Cannot repair torchaudio without a healthy supported Torch runtime: " + $probe.Reason)
        return $false
    }
    $contract = GetMatchedTorchaudioContract $BackendName
    LogProgress ("Repairing matched torchaudio runtime: " + $contract.Requirement)
    InstallWithPip $PythonPath @(
        "--upgrade", "--force-reinstall", "--no-deps",
        "--index-url", $contract.Index,
        $contract.Requirement
    ) "Install matched torchaudio runtime"
    if ($LASTEXITCODE -ne 0) { return $false }
    $probe = TestMainTorchAudioRuntime $PythonPath $BackendName
    $script:torchAudioOk = ($probe.Status -eq "ok")
    if (-not $script:torchAudioOk) {
        LogLine ("Matched torchaudio verification failed: " + $probe.Reason)
    }
    return $script:torchAudioOk
}

function GetReadyToGoStatePath {
    return Join-Path $RuntimeBase "state\\ready_to_go.env"
}

function VerifyCoreModelCache([string]$ModelDir) {
    $specs = [ordered]@{
        fast = @("htdemucs.yaml", "955717e8-8726e21a.th")
        quality = @("htdemucs_ft.yaml", "f7e0c4bc-ba3fe64a.th", "d12395a8-e57c48e6.th", "92cfc3b6-ef3bcb9c.th", "04573f0d-f3cf25b2.th")
        sixstem = @("htdemucs_6s.yaml", "5c90dfd2-34c22ccb.th")
    }
    $result = [ordered]@{
        model_dir = $ModelDir
        fast = "missing"
        quality = "missing"
        sixstem = "missing"
    }
    foreach ($entry in $specs.GetEnumerator()) {
        $ok = $true
        foreach ($name in $entry.Value) {
            if (-not (Test-Path -LiteralPath (Join-Path $ModelDir $name))) {
                $ok = $false
                break
            }
        }
        $result[$entry.Key] = if ($ok) { "ok" } else { "missing" }
    }
    return $result
}

# A folder as a Python string: r"..." cannot end in a backslash, as a drive root such as D:\ does.
function ConvertTo-PythonLiteral([string]$Value) {
    return "'" + $Value.Replace('\', '\\').Replace("'", "\'") + "'"
}

function EnsureCoreModelCache([string]$PythonPath, [string]$ModelDir) {
    if ([string]::IsNullOrWhiteSpace($PythonPath) -or -not (Test-Path -LiteralPath $PythonPath)) { return $false }
    if ([string]::IsNullOrWhiteSpace($ModelDir)) { return $false }
    try {
        New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
    } catch {
        LogLine ("Core model directory create failed: " + $_.Exception.Message)
        return $false
    }
    $before = VerifyCoreModelCache $ModelDir
    if ($before.fast -eq "ok" -and $before.quality -eq "ok" -and $before.sixstem -eq "ok") {
        LogProgress ("Core model cache already present: " + $ModelDir)
        return $true
    }
    if (-not (EnsureSharedModelDownloadChecks $ModelDir)) {
        LogLine "Core model prefetch could not prepare download_checks.json"
        return $false
    }
    $resolvedFfmpeg = ResolveWindowsFfmpegPath -AllowInstall
    if ([string]::IsNullOrWhiteSpace($resolvedFfmpeg) -or -not (Test-Path -LiteralPath $resolvedFfmpeg)) {
        LogLine "Core model prefetch could not resolve FFmpeg"
        return $false
    }
    LogProgress ("Core model prefetch using FFmpeg: " + $resolvedFfmpeg)
    $prefetchCode = @"
import os
from audio_separator.separator import Separator
from stemwerk_core.models import resolve_audio_separator_model_id

model_dir = $(ConvertTo-PythonLiteral $ModelDir)
def demucs_contract(separator):
    supported = separator.list_supported_model_files()
    demucs = supported.get("Demucs", {}) if isinstance(supported, dict) else {}
    names = []
    for entry in demucs.values():
        if isinstance(entry, dict):
            names.extend(str(name) for name in entry.keys() if "demucs" in str(name).lower())
    print("STEMWERK_CORE_MODEL_SUPPORTED_DEMUCS=" + ",".join(sorted(set(names))))
for model_name in ("htdemucs", "htdemucs_ft", "htdemucs_6s"):
    sep = Separator(model_file_dir=model_dir, output_dir=".", output_format="wav")
    demucs_contract(sep)
    sep.load_model(resolve_audio_separator_model_id(model_name))
print("STEMWERK_CORE_MODEL_PREFETCH ok")
"@
    InvokeWithResolvedFfmpegEnvironment $resolvedFfmpeg {
        RunHidden $PythonPath @("-c", $prefetchCode) "Prefetch core model cache" | Out-Null
    } | Out-Null
    if ($LASTEXITCODE -ne 0) {
        LogLine ("Core model prefetch failed for cache: " + $ModelDir)
        return $false
    }
    $after = VerifyCoreModelCache $ModelDir
    return ($after.fast -eq "ok" -and $after.quality -eq "ok" -and $after.sixstem -eq "ok")
}

function WriteReadyToGoState([string]$RuntimeKind, [string]$RuntimeStatus, [string]$DrumsepModelStatus, [hashtable]$CoreStatus, [string]$Detail, [string]$MainRuntimeStatus = "") {
    $readyPath = GetReadyToGoStatePath
    if (-not $script:FfmpegValidated) {
        Remove-Item -LiteralPath $readyPath -Force -ErrorAction SilentlyContinue
        LogProgress ("ready_to_go_state_written=0 reason=" + $script:FfmpegValidationReason)
        return
    }
    $modelDir = if ($CoreStatus -and $CoreStatus.Contains("model_dir")) { [string]$CoreStatus["model_dir"] } else { Join-Path $RuntimeBase "models" }
    $fastStatus = if ($CoreStatus -and $CoreStatus.Contains("fast")) { [string]$CoreStatus["fast"] } else { "missing" }
    $qualityStatus = if ($CoreStatus -and $CoreStatus.Contains("quality")) { [string]$CoreStatus["quality"] } else { "missing" }
    $sixStemStatus = if ($CoreStatus -and $CoreStatus.Contains("sixstem")) { [string]$CoreStatus["sixstem"] } else { "missing" }
    $runtimeKindValue = if ([string]::IsNullOrWhiteSpace($RuntimeKind)) { "unknown" } else { $RuntimeKind }
    $runtimeStatusValue = if ([string]::IsNullOrWhiteSpace($RuntimeStatus)) { "missing" } else { $RuntimeStatus }
    $drumsepModelValue = if ([string]::IsNullOrWhiteSpace($DrumsepModelStatus)) { "missing" } else { $DrumsepModelStatus }
    $detailValue = if ([string]::IsNullOrWhiteSpace($Detail)) { "" } else { $Detail }
    if (Test-DrumSeparationDeselected) {
        $runtimeStatusValue = "skipped"
        $drumsepModelValue = "skipped"
    }
    $mainRuntimeStatus = if ([string]::IsNullOrWhiteSpace($MainRuntimeStatus)) { $runtimeStatusValue } else { $MainRuntimeStatus }
    $readyStatus = "ok"
    if ($fastStatus -ne "ok" -or $qualityStatus -ne "ok" -or $sixStemStatus -ne "ok" -or ($drumsepModelValue -ne "ok" -and $drumsepModelValue -ne "skipped")) {
        $readyStatus = "missing"
    }
    if ($runtimeStatusValue -eq "broken") {
        $readyStatus = "broken"
    } elseif ($runtimeStatusValue -ne "ok" -and $runtimeStatusValue -ne "skipped") {
        $readyStatus = "missing"
    }
    if ($mainRuntimeStatus -ne "ok") {
        $readyStatus = "repair_required"
    }
    $normalModelReady = if ($mainRuntimeStatus -eq "ok" -and $fastStatus -eq "ok") { "yes" } else { "no" }
    $qualityReady = if ($mainRuntimeStatus -eq "ok" -and $qualityStatus -eq "ok") { "yes" } else { "no" }
    $sixStemReady = if ($mainRuntimeStatus -eq "ok" -and $sixStemStatus -eq "ok") { "yes" } else { "no" }
    $directKitReady = if ($runtimeStatusValue -eq "ok" -and $drumsepModelValue -eq "ok") { "yes" } else { "no" }
    $kitSplitReady = if ($normalModelReady -eq "yes" -and $directKitReady -eq "yes") { "yes" } else { "no" }
    $timestamp = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
    $readyLines = @(
        "READY_TO_GO_STATUS=$readyStatus",
        "READY_TO_GO_DETAIL=$detailValue",
        "READY_TO_GO_LAST_CHECK_UTC=$timestamp",
        "MAIN_RUNTIME_STATUS=$mainRuntimeStatus",
        "CORE_MODEL_CACHE_DIR=$modelDir",
        "CORE_MODEL_FAST_STATUS=$fastStatus",
        "CORE_MODEL_QUALITY_STATUS=$qualityStatus",
        "CORE_MODEL_6STEM_STATUS=$sixStemStatus",
        "DRUMSEP_READY_RUNTIME=$runtimeKindValue",
        "DRUMSEP_READY_RUNTIME_STATUS=$runtimeStatusValue",
        "DRUMSEP_READY_MODEL_STATUS=$drumsepModelValue",
        "NORMAL_STEMS_MODEL_READY=$normalModelReady",
        "QUALITY_READY=$qualityReady",
        "SIX_STEM_READY=$sixStemReady",
        "DIRECT_KIT_READY=$directKitReady",
        "KIT_SPLIT_READY=$kitSplitReady"
    )
    [System.IO.File]::WriteAllText(
        $readyPath,
        ([string]::Join("`n", $readyLines) + "`n"),
        [System.Text.UTF8Encoding]::new($false)
    )
    return $true
}

function GetReadyToGoRuntimeState([string]$BackendName) {
    $result = @{
        RuntimeKind = if ([string]::IsNullOrWhiteSpace($BackendName)) { "cpu" } else { $BackendName }
        RuntimeStatus = "missing"
        DrumsepModelStatus = "missing"
        Detail = ""
    }
    $statePath = switch ($BackendName) {
        "cuda" { Join-Path $RuntimeBase "state\drumsep_runtime_cuda.env" }
        "directml" { Join-Path $RuntimeBase "state\drumsep_runtime_directml.env" }
        default { Join-Path $RuntimeBase "state\drumsep_runtime.env" }
    }
    if (-not (Test-Path -LiteralPath $statePath)) {
        return $result
    }
    foreach ($line in Get-Content -LiteralPath $statePath -Encoding UTF8 -ErrorAction SilentlyContinue) {
        if ($line -match "^([^=]+)=(.*)$") {
            $key = $matches[1]
            $value = $matches[2]
            switch ($BackendName) {
                "cuda" {
                    if ($key -eq "DRUMSEP_CUDA_RUNTIME_STATUS") { $result.RuntimeStatus = $value }
                    elseif ($key -eq "DRUMSEP_CUDA_MODEL_STATUS") { $result.DrumsepModelStatus = $value }
                    elseif ($key -eq "DRUMSEP_CUDA_RUNTIME_DETAIL") { $result.Detail = $value }
                }
                "directml" {
                    if ($key -eq "DRUMSEP_DIRECTML_RUNTIME_STATUS") { $result.RuntimeStatus = $value }
                    elseif ($key -eq "DRUMSEP_DIRECTML_MODEL_STATUS") { $result.DrumsepModelStatus = $value }
                    elseif ($key -eq "DRUMSEP_DIRECTML_RUNTIME_DETAIL") { $result.Detail = $value }
                }
                default {
                    if ($key -eq "DRUMSEP_RUNTIME_STATUS") { $result.RuntimeStatus = $value }
                    elseif ($key -eq "DRUMSEP_MODEL_STATUS") { $result.DrumsepModelStatus = $value }
                    elseif ($key -eq "DRUMSEP_RUNTIME_DETAIL") { $result.Detail = $value }
                }
            }
        }
    }
    return $result
}

function ReadEnvMap([string]$Path) {
    $result = @{}
    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path)) {
        return $result
    }
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8 -ErrorAction SilentlyContinue) {
        if ($line -match "^([^=]+)=(.*)$") {
            $result[$matches[1]] = $matches[2]
        }
    }
    return $result
}

function GetMainRuntimePythonPath {
    $capPath = Join-Path $RuntimeBase "state\\capabilities.env"
    $capState = ReadEnvMap $capPath
    $pythonPath = [string]$capState["PYTHON_PATH"]
    if (-not [string]::IsNullOrWhiteSpace($pythonPath) -and (Test-Path -LiteralPath $pythonPath)) {
        return $pythonPath
    }
    if (Test-Path -LiteralPath $venvPy) {
        return $venvPy
    }
    return $null
}

function ProbeMainRuntimeReady([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath) -or -not (Test-Path -LiteralPath $PythonPath)) {
        return @{ Status = "missing"; Detail = "python_missing" }
    }
    $torchAudioProbe = TestMainTorchAudioRuntime $PythonPath $BackendName
    if ($torchAudioProbe.Status -ne "ok") {
        return @{ Status = "repair_required"; Detail = [string]$torchAudioProbe.Reason }
    }
    $probeBackend = if ([string]::IsNullOrWhiteSpace($BackendName)) { "cpu" } else { $BackendName }
    $probeResultPath = Join-Path $RuntimeBase "state\\main_runtime_ready_probe.txt"
    if (Test-Path -LiteralPath $probeResultPath) {
        Remove-Item -LiteralPath $probeResultPath -Force -ErrorAction SilentlyContinue
    }
    $probeCode = @'
import os
from pathlib import Path

result_path = Path(os.environ["STEMWERK_MAIN_READY_RESULT"])
backend = os.environ.get("STEMWERK_BACKEND", "cpu")
errors = []
for mod_name in ("audio_separator", "onnxruntime", "stemwerk_core"):
    try:
        __import__(mod_name)
    except Exception as exc:
        errors.append(mod_name + "_import_failed:" + str(exc))
try:
    import torch
    if backend == "cuda":
        if not bool(torch.cuda.is_available()) or int(torch.cuda.device_count()) <= 0:
            errors.append("cuda_runtime_probe_failed")
        else:
            # is_available()/device_count() only prove the driver is visible; launch a
            # real kernel so a cu121-era build on a Blackwell (sm_120) GPU is not
            # declared ready when it is unable to actually execute a separation.
            try:
                tensor = torch.ones((1, 1, 8, 8), dtype=torch.float32, device="cuda:0")
                weight = torch.ones((1, 1, 3, 3), dtype=torch.float32, device="cuda:0")
                out = torch.nn.functional.conv2d(tensor, weight)
                torch.cuda.synchronize()
                _ = float(out.detach().cpu().sum().item())
            except Exception as exc:
                errors.append("cuda_kernel_unavailable:" + str(exc))
except Exception as exc:
    errors.append("torch_import_failed:" + str(exc))
try:
    import torchaudio
    torch_core = str(torch.__version__).split("+", 1)[0]
    audio_core = str(torchaudio.__version__).split("+", 1)[0]
    if torch_core != audio_core:
        errors.append("torchaudio_version_mismatch")
except Exception:
    errors.append("torchaudio_missing")
if errors:
    result_path.write_text("broken|" + ";".join(errors), encoding="utf-8")
else:
    result_path.write_text("ok", encoding="utf-8")
'@
    $previousBackend = $env:STEMWERK_BACKEND
    $previousResultPath = $env:STEMWERK_MAIN_READY_RESULT
    try {
        $env:STEMWERK_BACKEND = $probeBackend
        $env:STEMWERK_MAIN_READY_RESULT = $probeResultPath
        RunHidden $PythonPath @("-c", $probeCode) "Probe main runtime ready" | Out-Null
    } finally {
        $env:STEMWERK_BACKEND = $previousBackend
        $env:STEMWERK_MAIN_READY_RESULT = $previousResultPath
    }
    $probeText = ""
    if (Test-Path -LiteralPath $probeResultPath) {
        $probeText = ([string](Get-Content -LiteralPath $probeResultPath -Encoding UTF8 -ErrorAction SilentlyContinue | Select-Object -First 1)).Trim()
    }
    if ($LASTEXITCODE -eq 0 -and $probeText -eq "ok") {
        LogProgress ("Main runtime ready probe passed: " + $PythonPath)
        return @{ Status = "ok"; Detail = "main_runtime_ok" }
    }
    if ($probeText -like "broken|*") {
        $detail = $probeText.Substring(7)
        LogProgress ("Main runtime ready probe failed: " + $detail)
        return @{ Status = "broken"; Detail = $detail }
    }
    LogProgress "Main runtime ready probe could not determine status"
    return @{ Status = "broken"; Detail = "probe_failed" }
}

function VerifyExistingReadyRuntime([string]$PreferredBackend) {
    $preferred = if ([string]::IsNullOrWhiteSpace($PreferredBackend)) { "cpu" } else { $PreferredBackend }
    if ($preferred -eq "cuda") {
        $cudaStatus = VerifyDrumsepCudaRuntime (GetDrumsepCudaRuntimePythonPath)
        if ($cudaStatus.Status -eq "ok") {
            return GetReadyToGoRuntimeState "cuda"
        }
        $directmlStatus = VerifyDrumsepDirectmlRuntime (GetDrumsepDirectmlRuntimePythonPath)
        if ($directmlStatus -eq "ok") {
            return GetReadyToGoRuntimeState "directml"
        }
        $cpuStatus = VerifyDrumsepRuntime (GetDrumsepRuntimePythonPath)
        if ($cpuStatus -eq "ok") {
            return GetReadyToGoRuntimeState "cpu"
        }
        $existing = GetReadyToGoRuntimeState "cuda"
        if ($existing.RuntimeStatus -ne "missing") { return $existing }
        $existing = GetReadyToGoRuntimeState "directml"
        if ($existing.RuntimeStatus -ne "missing") { return $existing }
        return GetReadyToGoRuntimeState "cpu"
    }
    if ($preferred -eq "directml") {
        $directmlStatus = VerifyDrumsepDirectmlRuntime (GetDrumsepDirectmlRuntimePythonPath)
        if ($directmlStatus -eq "ok") {
            return GetReadyToGoRuntimeState "directml"
        }
        $cpuStatus = VerifyDrumsepRuntime (GetDrumsepRuntimePythonPath)
        if ($cpuStatus -eq "ok") {
            return GetReadyToGoRuntimeState "cpu"
        }
        $cudaStatus = VerifyDrumsepCudaRuntime (GetDrumsepCudaRuntimePythonPath)
        if ($cudaStatus.Status -eq "ok") {
            return GetReadyToGoRuntimeState "cuda"
        }
        $existing = GetReadyToGoRuntimeState "directml"
        if ($existing.RuntimeStatus -ne "missing") { return $existing }
        $existing = GetReadyToGoRuntimeState "cpu"
        if ($existing.RuntimeStatus -ne "missing") { return $existing }
        return GetReadyToGoRuntimeState "cuda"
    }
    $cpuStatus = VerifyDrumsepRuntime (GetDrumsepRuntimePythonPath)
    if ($cpuStatus -eq "ok") {
        return GetReadyToGoRuntimeState "cpu"
    }
    $cudaStatus = VerifyDrumsepCudaRuntime (GetDrumsepCudaRuntimePythonPath)
    if ($cudaStatus.Status -eq "ok") {
        return GetReadyToGoRuntimeState "cuda"
    }
    $directmlStatus = VerifyDrumsepDirectmlRuntime (GetDrumsepDirectmlRuntimePythonPath)
    if ($directmlStatus -eq "ok") {
        return GetReadyToGoRuntimeState "directml"
    }
    $existing = GetReadyToGoRuntimeState "cpu"
    if ($existing.RuntimeStatus -ne "missing") { return $existing }
    $existing = GetReadyToGoRuntimeState "cuda"
    if ($existing.RuntimeStatus -ne "missing") { return $existing }
    return GetReadyToGoRuntimeState "directml"
}

function RunReadyToGoVerifyOnly {
    WriteBootstrapGuard "running" "ready_to_go_verify"
    $script:StepIndex = 0
    $script:StepTotal = 3
    Step "ready_to_go_prepare" "Preparing ready-to-go verify"

    $capPath = Join-Path $RuntimeBase "state\\capabilities.env"
    $capState = ReadEnvMap $capPath
    $readyBackend = [string]$capState["BACKEND"]
    if ([string]::IsNullOrWhiteSpace($readyBackend)) { $readyBackend = $backend }
    if ([string]::IsNullOrWhiteSpace($readyBackend)) { $readyBackend = "cpu" }
    $mainPython = GetMainRuntimePythonPath

    Step "ready_to_go_verify" "Verifying existing runtimes"
    $mainProbe = ProbeMainRuntimeReady $mainPython $readyBackend
    $mainReadyStatus = [string]$mainProbe.Status
    $mainReadyDetail = [string]$mainProbe.Detail

    $resolvedFfmpeg = ResolveWindowsFfmpegPath
    if ($resolvedFfmpeg -and (Test-Path -LiteralPath $resolvedFfmpeg)) {
        LogProgress ("ffmpeg_existing_ok=" + $resolvedFfmpeg)
        LogProgress "ffmpeg_download_skipped=existing_ok"
    } else {
        LogProgress "ffmpeg_existing_ok=missing"
        $mainReadyStatus = "missing_ffmpeg"
        $mainReadyDetail = $script:FfmpegValidationReason
    }

    $readyRuntimeState = if (Test-DrumSeparationDeselected) {
        @{ RuntimeKind = $readyBackend; RuntimeStatus = "skipped"; DrumsepModelStatus = "skipped"; Detail = "" }
    } else {
        VerifyExistingReadyRuntime $readyBackend
    }
    $readyRuntime = [string]$readyRuntimeState.RuntimeKind
    $readyRuntimeStatus = [string]$readyRuntimeState.RuntimeStatus
    $readyDrumsepModelStatus = [string]$readyRuntimeState.DrumsepModelStatus
    $readyDetail = [string]$readyRuntimeState.Detail
    if ([string]::IsNullOrWhiteSpace($readyDetail)) {
        $readyDetail = $mainReadyDetail
    } elseif ($mainReadyStatus -ne "ok") {
        $readyDetail = "main_runtime_${mainReadyStatus}:$mainReadyDetail;drumsep:$readyDetail"
    }
    $readyCoreStatus = VerifyCoreModelCache (GetDrumsepModelDir)

    Step "ready_to_go_write" "Writing ready-to-go state"
    if ($mainReadyStatus -eq "ok" -and ($readyRuntimeStatus -eq "ok" -or $readyRuntimeStatus -eq "skipped")) {
        $status = "ok"
        $statusReason = ""
    } else {
        $status = "repair_required"
        $statusReason = $mainReadyDetail
    }
    $readyMarkerWritten = WriteReadyToGoState $readyRuntime $readyRuntimeStatus $readyDrumsepModelStatus $readyCoreStatus $readyDetail $mainReadyStatus
    $readyStatePath = GetReadyToGoStatePath
    $normalizedReadyStatePath = [System.IO.Path]::GetFullPath($readyStatePath)
    $normalizedStateFile = if ([string]::IsNullOrWhiteSpace($StateFile)) { "" } else { [System.IO.Path]::GetFullPath($StateFile) }
    LogProgress ("ready_to_go_state_file=" + $readyStatePath)
    LogProgress ("ready_to_go_state_written=" + $(if ($readyMarkerWritten) { "1" } else { "0" }))
    $readyState = ReadEnvMap $readyStatePath
    LogProgress ("ready_to_go_status=" + [string]$readyState["READY_TO_GO_STATUS"])
    if ($normalizedStateFile -and ($normalizedStateFile -ieq $normalizedReadyStatePath)) {
        LogProgress "ready_to_go_state_persists_in_state_file=1"
    } else {
        WriteState $status $statusReason
    }
    if ($status -eq "ok") {
        WriteBootstrapGuard "ok" "completed"
        LogProgress "Ready-to-go verify finished successfully"
        exit 0
    }
    WriteBootstrapGuard "failed" $statusReason
    LogProgress ("Ready-to-go verify finished with status=" + $mainReadyStatus + " detail=" + $readyDetail)
    exit 1
}

function InstallAudioRuntimeDependencies([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }
    $deps = GetAudioRuntimeDependencyList $BackendName
    $args = @("--upgrade")
    if ($BackendName -eq "cuda" -and -not (HasBundledWheels)) {
        $args += @("--extra-index-url", $pytorchCudaIndex)
    }
    $args += GetAudioConstraints $BackendName
    $args += $deps
    LogProgress "Installing curated audio runtime dependencies"
    InstallWithPip $PythonPath $args "Install audio runtime dependencies"
    return ($LASTEXITCODE -eq 0)
}

function EnsureJuliusRuntime([string]$PythonPath) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }

    RunHidden $PythonPath @("-c", "import julius") "Verify julius runtime" | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $script:juliusOk = $true
        return $true
    }

    if (-not (Test-Path -LiteralPath (Join-Path $bundledJuliusDir "pyproject.toml"))) {
        LogLine ("Bundled julius fallback is missing: " + $bundledJuliusDir)
        return $false
    }

    LogProgress "Installing bundled julius fallback"
    InstallWithPip $PythonPath @("--upgrade", "--force-reinstall", "--no-build-isolation", "--no-deps", $bundledJuliusDir) "Install julius fallback"
    if ($LASTEXITCODE -ne 0) {
        return $false
    }

    RunHidden $PythonPath @("-c", "import julius") "Verify julius runtime" | Out-Null
    $script:juliusOk = ($LASTEXITCODE -eq 0)
    return $script:juliusOk
}

function EnsureSamplerateRuntime([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }

    RunHidden $PythonPath @("-c", "import samplerate") "Verify samplerate runtime" | Out-Null
    if ($LASTEXITCODE -eq 0) {
        return $true
    }

    LogStatusDetail "samplerate dependency is missing. Attempting automatic repair."
    $samplerateArgs = @("--upgrade")
    $samplerateArgs += GetAudioConstraints $BackendName
    $samplerateArgs += "samplerate==0.1.0"
    InstallWithPip $PythonPath $samplerateArgs "Install samplerate runtime"

    RunHidden $PythonPath @("-c", "import samplerate") "Verify samplerate runtime" | Out-Null
    if ($LASTEXITCODE -eq 0) {
        return $true
    }

    LogLine "samplerate runtime is still missing after repair attempt."
    LogStatusDetail "samplerate is still missing after repair. Offline/bundled setup cannot continue as OK; run SETUP/Repair."
    return $false
}

function EnsureOnnxRuntime([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }

    if ($BackendName -eq "directml") {
        $verifyCode = 'import sys, onnxruntime as ort; providers=ort.get_available_providers() or []; has_dml="DmlExecutionProvider" in providers; print(f"STEMWERK_ONNX_CHECK backend=directml has_dml={has_dml} providers={providers}"); sys.exit(0 if has_dml else 1)'
    } else {
        $verifyCode = 'import onnxruntime as ort; print(f"STEMWERK_ONNX_CHECK backend=cpu version={getattr(ort, ''__version__'', '''')}")'
    }

    RunHidden $PythonPath @("-c", $verifyCode) "Verify ONNX Runtime" | Out-Null
    if ($LASTEXITCODE -eq 0) {
        return $true
    }

    $onnxPackage = GetOnnxRuntimePackage $BackendName
    $onnxArgs = @("--upgrade")
    $onnxArgs += GetAudioConstraints $BackendName
    $onnxArgs += $onnxPackage
    LogProgress ("Installing " + $onnxPackage)
    InstallWithPip $PythonPath $onnxArgs "Install ONNX Runtime"
    if ($LASTEXITCODE -ne 0) {
        return $false
    }

    RunHidden $PythonPath @("-c", $verifyCode) "Verify ONNX Runtime" | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function VerifyAudioSeparatorRuntime([string]$PythonPath, [string]$BackendName) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return $false }

    $verifyCode = 'import audio_separator, onnxruntime; from audio_separator.separator import Separator; print("STEMWERK_AUDIO_SEPARATOR_CHECK ok=1")'
    RunHidden $PythonPath @("-c", $verifyCode) "Verify audio-separator runtime" | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function InstallAndVerifyAudioSeparator([string]$PythonPath, [string]$BackendName, [string]$PackageName, [string]$Description) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return "audio_separator_install_failed" }
    if ([string]::IsNullOrWhiteSpace($PackageName)) { return "audio_separator_install_failed" }

    $audioConstraints = GetAudioConstraints $BackendName
    $audioArgs = @()
    if ($BackendName -ne "directml") {
        $audioArgs += "--upgrade"
    }
    $audioArgs += $audioConstraints
    $audioArgs += "--no-deps"
    $audioArgs += $PackageName

    LogProgress ("Installing " + $PackageName)
    LogLine ("Installing " + $PackageName)
    InstallWithPip $PythonPath $audioArgs $Description
    if ($LASTEXITCODE -ne 0) {
        return "audio_separator_install_failed"
    }

    if (-not (InstallAudioRuntimeDependencies $PythonPath $BackendName)) {
        return "audio_runtime_deps_install_failed"
    }

    if (-not (EnsureMatchedTorchaudioRuntime $PythonPath $BackendName)) {
        return "torchaudio_runtime_repair_failed"
    }

    if (-not (EnsureJuliusRuntime $PythonPath)) {
        return "julius_install_failed"
    }

    $script:samplerateOk = EnsureSamplerateRuntime $PythonPath $BackendName
    if (-not $script:samplerateOk) {
        return "samplerate_install_failed"
    }

    if (-not (EnsureOnnxRuntime $PythonPath $BackendName)) {
        return "onnxruntime_install_failed"
    }

    if (-not (VerifyAudioSeparatorRuntime $PythonPath $BackendName)) {
        return "audio_separator_runtime_check_failed"
    }

    return "ok"
}

function GetDrumsepRuntimePythonPath {
    return Join-Path $RuntimeBase ".venv-drumsep\\Scripts\\python.exe"
}

function GetDrumsepDirectmlRuntimePythonPath {
    return Join-Path $RuntimeBase ".venv-drumsep-directml\\Scripts\\python.exe"
}

function GetDrumsepCudaRuntimePythonPath {
    return Join-Path $RuntimeBase ".venv-drumsep-cuda\\Scripts\\python.exe"
}

function GetDrumsepModelDir {
    # Component Setup passes the model directory it verified.
    if (-not [string]::IsNullOrWhiteSpace($env:STEMWERK_COMPONENT_MODEL_DIR)) {
        return $env:STEMWERK_COMPONENT_MODEL_DIR
    }
    $saved = Join-Path $RuntimeBase "state\model_dir.txt"
    if (Test-Path -LiteralPath $saved) {
        $value = ([string](Get-Content -LiteralPath $saved -Raw -Encoding UTF8)).Trim()
        if ($value) { return $value }
    }
    return Join-Path $RuntimeBase "models"
}

function GetDrumsepModelFilePath {
    return Join-Path (GetDrumsepModelDir) $drumsepModelFileName
}

function GetDrumsepModelYamlPath {
    return Join-Path (GetDrumsepModelDir) $drumsepModelYamlName
}

function GetDrumsepRuntimeStatePath {
    return Join-Path $RuntimeBase "state\\drumsep_runtime.env"
}

function GetDrumsepDirectmlRuntimeStatePath {
    return Join-Path $RuntimeBase "state\\drumsep_runtime_directml.env"
}

function GetDrumsepCudaRuntimeStatePath {
    return Join-Path $RuntimeBase "state\\drumsep_runtime_cuda.env"
}

function WriteDrumsepState([string]$State, [string]$ModelStatus, [string]$Reason) {
    $drumsepPython = GetDrumsepRuntimePythonPath
    $modelFile = GetDrumsepModelFilePath
    $modelYaml = GetDrumsepModelYamlPath
    if ($ModelStatus -eq "missing" -and (Test-Path -LiteralPath $modelFile) -and (Test-Path -LiteralPath $modelYaml)) {
        $ModelStatus = "ok"
    }
    $timestamp = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
    $lines = @(
        "STATUS=$State",
        "STATUS_REASON=$Reason",
        "DRUMSEP_RUNTIME_STATUS=$State",
        "DRUMSEP_RUNTIME_DETAIL=$Reason",
        "DRUMSEP_PYTHON=$drumsepPython",
        "DRUMSEP_LAST_CHECK_UTC=$timestamp",
        "DRUMSEP_MODEL_STATUS=$ModelStatus",
        "DRUMSEP_MODEL_FILE=$modelFile",
        "DRUMSEP_MODEL_YAML=$modelYaml",
        "DRUMSEP_OFFLINE_PAYLOAD_STATUS=$script:DrumsepOfflinePayloadStatus",
        "DRUMSEP_OFFLINE_PAYLOAD_SOURCE=$script:DrumsepOfflinePayloadSource",
        "DRUMSEP_OFFLINE_PAYLOAD_REASON=$script:DrumsepOfflinePayloadReason",
        "DRUMSEP_MODEL_SOURCE=$script:DrumsepModelSource",
        "DRUMSEP_RUNTIME_WHEEL_SOURCE=$script:DrumsepRuntimeWheelSource",
        "DRUMSEP_AUDIO_SEPARATOR_VERSION=",
        "DRUMSEP_NUMPY_VERSION=",
        "DRUMSEP_TORCH_VERSION=",
        "DRUMSEP_ONNX_VERSION=",
        "DRUMSEP_ONNXRUNTIME_VERSION=",
        "DRUMSEP_ONNX2TORCH_VERSION=",
        "DRUMSEP_ONNX2TORCH_PY313_VERSION="
    )

    if (Test-Path -LiteralPath $drumsepPython) {
        try {
            $versionCode = @'
import importlib.metadata as metadata
for env_key, dist_name in (
    ("DRUMSEP_AUDIO_SEPARATOR_VERSION", "audio-separator"),
    ("DRUMSEP_NUMPY_VERSION", "numpy"),
    ("DRUMSEP_TORCH_VERSION", "torch"),
    ("DRUMSEP_ONNX_VERSION", "onnx"),
    ("DRUMSEP_ONNXRUNTIME_VERSION", "onnxruntime"),
    ("DRUMSEP_ONNX2TORCH_VERSION", "onnx2torch"),
    ("DRUMSEP_ONNX2TORCH_PY313_VERSION", "onnx2torch-py313"),
):
    try:
        value = metadata.version(dist_name)
    except Exception:
        value = ""
    print(f"{env_key}={value}")
'@
            $versionOut = & $drumsepPython -c $versionCode 2>$null
            if ($LASTEXITCODE -eq 0 -and $versionOut) {
                $lines = @($lines | Where-Object { $_ -notmatch "^DRUMSEP_(AUDIO_SEPARATOR|NUMPY|TORCH|ONNX|ONNXRUNTIME|ONNX2TORCH|ONNX2TORCH_PY313)_VERSION=" })
                $lines += $versionOut
            }
        } catch {
        }
    }

    [IO.File]::WriteAllLines((GetDrumsepRuntimeStatePath), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}

function WriteDrumsepDirectmlState([string]$State, [string]$ModelStatus, [string]$Reason) {
    $drumsepPython = GetDrumsepDirectmlRuntimePythonPath
    $modelFile = GetDrumsepModelFilePath
    $modelYaml = GetDrumsepModelYamlPath
    if ($ModelStatus -eq "missing" -and (Test-Path -LiteralPath $modelFile) -and (Test-Path -LiteralPath $modelYaml)) {
        $ModelStatus = "ok"
    }
    $timestamp = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
    $audioSeparatorVersionValue = ""
    $numpyVersionValue = ""
    $torchVersionValue = ""
    $torchVisionVersionValue = ""
    $torchDirectMlVersionValue = ""
    $onnxVersionValue = ""
    $onnxRuntimeDirectMlVersionValue = ""
    $onnx2TorchVersionValue = ""
    $librosaVersionValue = ""
    $samplerateVersionValue = ""
    $soundFileVersionValue = ""
    $torchDirectmlStatusValue = ""
    $directmlDeviceValue = ""
    $directmlDeviceCountValue = ""
    $ortDirectmlProviderValue = ""
    $ortAvailableProvidersValue = ""
    if ($State -eq "ok") {
        $audioSeparatorVersionValue = $drumsepAudioSeparatorVersion
        $numpyVersionValue = $drumsepNumpyVersion
        $torchVersionValue = $torchVersion
        $torchVisionVersionValue = $torchVisionVersion
        $torchDirectMlVersionValue = $torchDirectMlVersion
        $onnxVersionValue = $drumsepOnnxVersion
        $onnxRuntimeDirectMlVersionValue = $onnxRuntimeDirectMlVersion
        $onnx2TorchVersionValue = $drumsepOnnx2TorchVersion
        $librosaVersionValue = $drumsepDirectMlLibrosaVersion
        $samplerateVersionValue = $drumsepDirectMlSamplerateVersion
        $soundFileVersionValue = $drumsepDirectMlSoundFileVersion
        $torchDirectmlStatusValue = "ok"
        $directmlDeviceValue = "privateuseone:0"
        $ortDirectmlProviderValue = "ok"
        $ortAvailableProvidersValue = "DmlExecutionProvider,CPUExecutionProvider"
    }
    $lines = @(
        "STATUS=$State",
        "STATUS_REASON=$Reason",
        "DRUMSEP_DIRECTML_RUNTIME_STATUS=$State",
        "DRUMSEP_DIRECTML_RUNTIME_DETAIL=$Reason",
        "DRUMSEP_DIRECTML_PYTHON=$drumsepPython",
        "DRUMSEP_DIRECTML_LAST_CHECK_UTC=$timestamp",
        "DRUMSEP_DIRECTML_MODEL_STATUS=$ModelStatus",
        "DRUMSEP_DIRECTML_MODEL_FILE=$modelFile",
        "DRUMSEP_DIRECTML_MODEL_YAML=$modelYaml",
        "DRUMSEP_OFFLINE_PAYLOAD_STATUS=$script:DrumsepOfflinePayloadStatus",
        "DRUMSEP_OFFLINE_PAYLOAD_SOURCE=$script:DrumsepOfflinePayloadSource",
        "DRUMSEP_OFFLINE_PAYLOAD_REASON=$script:DrumsepOfflinePayloadReason",
        "DRUMSEP_MODEL_SOURCE=$script:DrumsepModelSource",
        "DRUMSEP_RUNTIME_WHEEL_SOURCE=$script:DrumsepRuntimeWheelSource",
        "DRUMSEP_DIRECTML_AUDIO_SEPARATOR_VERSION=$audioSeparatorVersionValue",
        "DRUMSEP_DIRECTML_NUMPY_VERSION=$numpyVersionValue",
        "DRUMSEP_DIRECTML_TORCH_VERSION=$torchVersionValue",
        "DRUMSEP_DIRECTML_TORCHVISION_VERSION=$torchVisionVersionValue",
        "DRUMSEP_DIRECTML_TORCH_DIRECTML_VERSION=$torchDirectMlVersionValue",
        "DRUMSEP_DIRECTML_ONNX_VERSION=$onnxVersionValue",
        "DRUMSEP_DIRECTML_ONNXRUNTIME_DIRECTML_VERSION=$onnxRuntimeDirectMlVersionValue",
        "DRUMSEP_DIRECTML_ONNX2TORCH_VERSION=$onnx2TorchVersionValue",
        "DRUMSEP_DIRECTML_LIBROSA_VERSION=$librosaVersionValue",
        "DRUMSEP_DIRECTML_SAMPLERATE_VERSION=$samplerateVersionValue",
        "DRUMSEP_DIRECTML_SOUNDFILE_VERSION=$soundFileVersionValue",
        "TORCH_DIRECTML_STATUS=$torchDirectmlStatusValue",
        "DIRECTML_DEVICE=$directmlDeviceValue",
        "DIRECTML_DEVICE_COUNT=$directmlDeviceCountValue",
        "ORT_DIRECTML_PROVIDER=$ortDirectmlProviderValue",
        "ORT_AVAILABLE_PROVIDERS=$ortAvailableProvidersValue"
    )

    [IO.File]::WriteAllLines((GetDrumsepDirectmlRuntimeStatePath), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}

function WriteDrumsepCudaState([string]$State, [string]$ModelStatus, [string]$Reason, [hashtable]$Probe = $null, [string]$FfmpegPath = "") {
    $drumsepPython = GetDrumsepCudaRuntimePythonPath
    $modelFile = GetDrumsepModelFilePath
    $modelYaml = GetDrumsepModelYamlPath
    if ($ModelStatus -eq "missing" -and (Test-Path -LiteralPath $modelFile) -and (Test-Path -LiteralPath $modelYaml)) {
        $ModelStatus = "ok"
    }
    $timestamp = [DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
    $probe = if ($Probe) { $Probe } else { @{} }
    $statusValue = if ($State -eq "running") { "running" } elseif ($State -eq "ok") { "ok" } else { "error" }
    $audioSeparatorVersionValue = [string]($probe["DRUMSEP_CUDA_AUDIO_SEPARATOR_VERSION"])
    $torchVersionValue = [string]($probe["DRUMSEP_CUDA_TORCH_VERSION"])
    $torchVisionVersionValue = [string]($probe["DRUMSEP_CUDA_TORCHVISION_VERSION"])
    $torchAudioVersionValue = [string]($probe["DRUMSEP_CUDA_TORCHAUDIO_VERSION"])
    $onnxRuntimeGpuVersionValue = [string]($probe["DRUMSEP_CUDA_ONNXRUNTIME_GPU_VERSION"])
    $cudaDeviceValue = [string]($probe["CUDA_DEVICE"])
    $cudaDeviceIdValue = [string]($probe["CUDA_DEVICE_ID"])
    $ortAvailableProvidersValue = [string]($probe["ORT_AVAILABLE_PROVIDERS"])
    $ffmpegStatusValue = [string]($probe["FFMPEG_STATUS"])
    $torchCudaStatusValue = [string]($probe["TORCH_CUDA_STATUS"])
    $ortCudaProviderValue = [string]($probe["ORT_CUDA_PROVIDER"])
    if ($State -eq "ok") {
        if ([string]::IsNullOrWhiteSpace($audioSeparatorVersionValue)) { $audioSeparatorVersionValue = $drumsepAudioSeparatorVersion }
        if ([string]::IsNullOrWhiteSpace($torchVersionValue)) { $torchVersionValue = "$torchCudaVersion$torchCudaSuffix" }
        if ([string]::IsNullOrWhiteSpace($torchVisionVersionValue)) { $torchVisionVersionValue = "$torchVisionCudaVersion$torchCudaSuffix" }
        if ([string]::IsNullOrWhiteSpace($torchAudioVersionValue)) { $torchAudioVersionValue = "$torchAudioCudaVersion$torchCudaSuffix" }
        if ([string]::IsNullOrWhiteSpace($onnxRuntimeGpuVersionValue)) { $onnxRuntimeGpuVersionValue = $onnxRuntimeGpuVersion }
        if ([string]::IsNullOrWhiteSpace($cudaDeviceIdValue)) { $cudaDeviceIdValue = "cuda:0" }
        if ([string]::IsNullOrWhiteSpace($ffmpegStatusValue)) { $ffmpegStatusValue = "ok" }
        if ([string]::IsNullOrWhiteSpace($torchCudaStatusValue)) { $torchCudaStatusValue = "ok" }
        if ([string]::IsNullOrWhiteSpace($ortCudaProviderValue)) { $ortCudaProviderValue = "ok" }
    }
    $lines = @(
        "STATUS=$statusValue",
        "STATUS_REASON=$Reason",
        "DRUMSEP_CUDA_RUNTIME_STATUS=$statusValue",
        "DRUMSEP_CUDA_RUNTIME_DETAIL=$Reason",
        "DRUMSEP_CUDA_PYTHON=$drumsepPython",
        "DRUMSEP_CUDA_LAST_CHECK_UTC=$timestamp",
        "DRUMSEP_CUDA_MODEL_STATUS=$ModelStatus",
        "DRUMSEP_CUDA_MODEL_FILE=$modelFile",
        "DRUMSEP_CUDA_MODEL_YAML=$modelYaml",
        "DRUMSEP_OFFLINE_PAYLOAD_STATUS=$script:DrumsepOfflinePayloadStatus",
        "DRUMSEP_OFFLINE_PAYLOAD_SOURCE=$script:DrumsepOfflinePayloadSource",
        "DRUMSEP_OFFLINE_PAYLOAD_REASON=$script:DrumsepOfflinePayloadReason",
        "DRUMSEP_MODEL_SOURCE=$script:DrumsepModelSource",
        "DRUMSEP_RUNTIME_WHEEL_SOURCE=$script:DrumsepRuntimeWheelSource",
        "DRUMSEP_CUDA_AUDIO_SEPARATOR_VERSION=$audioSeparatorVersionValue",
        "DRUMSEP_CUDA_TORCH_VERSION=$torchVersionValue",
        "DRUMSEP_CUDA_TORCHVISION_VERSION=$torchVisionVersionValue",
        "DRUMSEP_CUDA_TORCHAUDIO_VERSION=$torchAudioVersionValue",
        "DRUMSEP_CUDA_ONNXRUNTIME_GPU_VERSION=$onnxRuntimeGpuVersionValue",
        "TORCH_CUDA_STATUS=$torchCudaStatusValue",
        "ORT_CUDA_PROVIDER=$ortCudaProviderValue",
        "CUDA_DEVICE=$cudaDeviceValue",
        "CUDA_DEVICE_ID=$cudaDeviceIdValue",
        "ORT_AVAILABLE_PROVIDERS=$ortAvailableProvidersValue",
        "FFMPEG_STATUS=$ffmpegStatusValue",
        "FFMPEG_PATH=$FfmpegPath"
    )
    [IO.File]::WriteAllLines((GetDrumsepCudaRuntimeStatePath), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}

function TestWindowsCudaCapableHost {
    $gpuNames = @()
    try {
        $gpuNames = @(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name)
    } catch {
        $gpuNames = @()
    }
    foreach ($name in $gpuNames) {
        if ([string]$name -match "NVIDIA") {
            return $true
        }
    }
    $nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($nvidiaSmi) {
        & $nvidiaSmi.Source -L | Out-Null
        if ($LASTEXITCODE -eq 0) {
            return $true
        }
    }
    return $false
}

function ResolveSupportedWindowsPython([string[]]$Candidates) {
    $resolved = $null
    foreach ($candidate in ($Candidates | Where-Object { $_ })) {
        if ((Test-Path -LiteralPath $candidate) -and -not (IsWindowsStorePython $candidate)) {
            if (TestSupportedPython $candidate) {
                $resolved = $candidate
                break
            }
            LogUnsupportedPython $candidate
        }
    }

    if (-not $resolved) {
        $cmd = Get-Command python -ErrorAction SilentlyContinue
        if ($cmd -and -not (IsWindowsStorePython $cmd.Source)) {
            if (TestSupportedPython $cmd.Source) {
                $resolved = $cmd.Source
            } else {
                LogUnsupportedPython $cmd.Source
            }
        }
    }

    if ($resolved -and -not (TestSupportedPython $resolved)) {
        LogUnsupportedPython $resolved
        $resolved = $null
    }

    if (-not $resolved) {
        LogProgress "Python not found; attempting direct install"
        $resolved = InstallPythonDirect
        if ($resolved -and -not (TestSupportedPython $resolved)) {
            LogUnsupportedPython $resolved
            $resolved = $null
        }
    }

    return $resolved
}

function EnsureSharedModelDownloadChecks([string]$ModelDir) {
    if ([string]::IsNullOrWhiteSpace($ModelDir)) { return $false }
    try {
        New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
        $checksPath = Join-Path $ModelDir "download_checks.json"
        $checks = @{
            current_version = ""
            current_version_ocl = ""
            current_version_mac = ""
            current_version_linux = ""
            vr_download_list = @{}
            mdx_download_list = @{}
            demucs_download_list = @{
                "Demucs v4: htdemucs" = @{
                    "955717e8-8726e21a.th" = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th"
                    "htdemucs.yaml" = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/htdemucs.yaml"
                }
                "Demucs v4: htdemucs_ft" = @{
                    "f7e0c4bc-ba3fe64a.th" = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/f7e0c4bc-ba3fe64a.th"
                    "d12395a8-e57c48e6.th" = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/d12395a8-e57c48e6.th"
                    "92cfc3b6-ef3bcb9c.th" = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/92cfc3b6-ef3bcb9c.th"
                    "04573f0d-f3cf25b2.th" = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/04573f0d-f3cf25b2.th"
                    "htdemucs_ft.yaml" = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/htdemucs_ft.yaml"
                }
                "Demucs v4: htdemucs_6s" = @{
                    "5c90dfd2-34c22ccb.th" = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th"
                    "htdemucs_6s.yaml" = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/htdemucs_6s.yaml"
                }
            }
            mdx_download_vip_list = @{}
            mdx23_download_list = @{}
            mdx23c_download_list = @{
                $drumsepModelEntryName = @{
                    $drumsepModelFileName = $drumsepModelYamlName
                }
            }
            mdx23c_download_vip_list = @{}
            roformer_download_list = @{}
            other_network_list_new = @{
                $drumsepModelEntryName = @{
                    $drumsepModelFileName = $drumsepModelCkptUrl
                    $drumsepModelYamlName = $drumsepModelYamlUrl
                }
            }
        }
        # Keep entries other components or tools added; only ours are updated.
        $merged = [ordered]@{}
        if (Test-Path -LiteralPath $checksPath) {
            try {
                $existing = Get-Content -LiteralPath $checksPath -Encoding UTF8 -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
                foreach ($property in $existing.PSObject.Properties) { $merged[$property.Name] = $property.Value }
            } catch {
                $backup = $checksPath + ".invalid-" + [DateTime]::UtcNow.ToString("yyyyMMddHHmmss")
                Copy-Item -LiteralPath $checksPath -Destination $backup -Force
                LogLine ("Unreadable download_checks.json preserved as " + $backup)
                $merged = [ordered]@{}
            }
        }
        foreach ($key in $checks.Keys) {
            if ($checks[$key] -is [hashtable]) {
                $entries = [ordered]@{}
                if ($merged.Contains($key) -and $merged[$key]) {
                    foreach ($property in $merged[$key].PSObject.Properties) { $entries[$property.Name] = $property.Value }
                }
                foreach ($name in $checks[$key].Keys) { $entries[$name] = $checks[$key][$name] }
                $merged[$key] = $entries
            } elseif (-not $merged.Contains($key)) {
                $merged[$key] = $checks[$key]
            }
        }
        $json = $merged | ConvertTo-Json -Depth 8
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        $tempPath = $checksPath + ".tmp"
        [System.IO.File]::WriteAllText($tempPath, $json, $utf8NoBom)
        if (Test-Path -LiteralPath $checksPath) {
            [System.IO.File]::Replace($tempPath, $checksPath, [NullString]::Value)
        } else {
            [System.IO.File]::Move($tempPath, $checksPath)
        }
        return $true
    } catch {
        LogLine ("Shared download_checks.json write failed: " + $_.Exception.Message)
        return $false
    }
}

function DownloadFileWithRetry([string]$Url, [string]$TargetPath, [string]$Label, [long]$MinimumBytes = 1) {
    if ([string]::IsNullOrWhiteSpace($Url) -or [string]::IsNullOrWhiteSpace($TargetPath)) { return $false }
    $tmpPath = $TargetPath + ".part"
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
            LogProgress ("Downloading " + $Label + " (attempt " + $attempt + "/3): " + $Url)
            Invoke-StemwerkDownload $Url $tmpPath (Split-Path -Leaf $TargetPath) | Out-Null
            if ((Get-Item -LiteralPath $tmpPath).Length -lt $MinimumBytes) {
                throw ("download_too_small:" + (Get-Item -LiteralPath $tmpPath).Length)
            }
            Move-Item -LiteralPath $tmpPath -Destination $TargetPath -Force
            return $true
        } catch {
            if ($_.Exception -is [OperationCanceledException]) {
                Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
                return $false
            }
            LogLine ("Download failed for " + $Label + " attempt " + $attempt + ": " + $_.Exception.Message + " url=" + $Url)
            Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds ([Math]::Min(5 * $attempt, 15))
        }
    }

    if ($curl -and -not (Test-SetupCancelRequested)) {
        try {
            Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
            LogProgress ("Retrying " + $Label + " with curl: " + $Url)
            $curlExit = RunHidden $curl.Source @(
                "-L",
                "--fail",
                "--retry", "3",
                "--retry-delay", "5",
                "--retry-all-errors",
                "--connect-timeout", "30",
                "--max-time", "1800",
                "-o", $tmpPath,
                $Url
            ) ("Download " + $Label + " via curl")
            if ($curlExit -eq 0 -and (Test-Path -LiteralPath $tmpPath) -and ((Get-Item -LiteralPath $tmpPath).Length -ge $MinimumBytes)) {
                Move-Item -LiteralPath $tmpPath -Destination $TargetPath -Force
                return $true
            }
            if ($curlExit -ne 0) {
                LogLine ("curl download failed for " + $Label + " exit=" + $curlExit + " url=" + $Url)
            } elseif (Test-Path -LiteralPath $tmpPath) {
                LogLine ("curl download too small for " + $Label + " bytes=" + (Get-Item -LiteralPath $tmpPath).Length + " minimum=" + $MinimumBytes + " url=" + $Url)
            } else {
                LogLine ("curl download missing output for " + $Label + " url=" + $Url)
            }
        } catch {
            LogLine ("curl download exception for " + $Label + ": " + $_.Exception.Message + " url=" + $Url)
        }
        Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
    }

    return $false
}

function Test-Sha256Match([string]$Path, [string]$ExpectedSha256) {
    if ([string]::IsNullOrWhiteSpace($ExpectedSha256)) { return $true }
    if (-not (Test-Path -LiteralPath $Path)) { return $false }
    try {
        $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    } catch {
        LogLine ("SHA-256 computation failed for " + $Path + ": " + $_.Exception.Message)
        return $false
    }
    return ($actual.ToLowerInvariant() -eq $ExpectedSha256.ToLowerInvariant())
}

function DrumsepAssetFailureStatusDetail() {
    if ($script:DrumsepAssetFailureReason -eq "model_integrity_failed") { return "model_integrity_failed" }
    return "model_download_failed"
}

function EnsureDrumsepAssets([string]$ModelDir) {
    $script:DrumsepAssetFailureReason = ""
    if ([string]::IsNullOrWhiteSpace($ModelDir)) { return $false }
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Installing bundled Kit Split model assets..."
        return (CopyBundledDrumsepAssets $ModelDir)
    }
    try {
        New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
    } catch {
        LogLine ("DrumSep model directory create failed: " + $_.Exception.Message)
        return $false
    }

    $assets = @(
        @{ Path = (Join-Path $ModelDir $drumsepModelFileName); Url = $drumsepModelCkptUrl; Label = "DrumSep model checkpoint"; MinimumBytes = $drumsepModelCkptMinimumBytes; Sha256 = $drumsepModelCkptSha256 },
        @{ Path = (Join-Path $ModelDir $drumsepModelYamlName); Url = $drumsepModelYamlUrl; Label = "DrumSep model YAML"; MinimumBytes = $drumsepModelYamlMinimumBytes; Sha256 = $drumsepModelYamlSha256 }
    )
    foreach ($asset in $assets) {
        if (Test-Path -LiteralPath $asset.Path) {
            $existingSize = (Get-Item -LiteralPath $asset.Path).Length
            if ($existingSize -ge $asset.MinimumBytes -and (Test-Sha256Match $asset.Path $asset.Sha256)) {
                LogProgress ($asset.Label + " already present: " + $asset.Path)
                continue
            }
            LogProgress ($asset.Label + " is incomplete/corrupt and will be re-downloaded: " + $asset.Path)
            Remove-Item -LiteralPath $asset.Path -Force -ErrorAction SilentlyContinue
        }
        if (-not (DownloadFileWithRetry $asset.Url $asset.Path $asset.Label $asset.MinimumBytes)) {
            LogLine ("DrumSep asset download failed: " + $asset.Url)
            return $false
        }
        if (-not (Test-Sha256Match $asset.Path $asset.Sha256)) {
            $actualHash = ""
            try { $actualHash = (Get-FileHash -LiteralPath $asset.Path -Algorithm SHA256).Hash } catch {}
            LogLine ("DrumSep asset failed checksum verification: " + $asset.Path + " expected=" + $asset.Sha256 + " actual=" + $actualHash + " url=" + $asset.Url)
            Remove-Item -LiteralPath $asset.Path -Force -ErrorAction SilentlyContinue
            $script:DrumsepAssetFailureReason = "model_integrity_failed"
            return $false
        }
    }

    return (EnsureSharedModelDownloadChecks $ModelDir)
}

function VerifyDrumsepRuntime([string]$PythonPath, [switch]$AllowInstall) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return "python_missing" }
    if (-not (Test-Path -LiteralPath $PythonPath)) { return "python_missing" }

    $modelDir = GetDrumsepModelDir
    $modelFile = GetDrumsepModelFilePath
    $modelYaml = GetDrumsepModelYamlPath
    if (-not (Test-Path -LiteralPath $modelFile) -or -not (Test-Path -LiteralPath $modelYaml)) {
        return "model_missing"
    }

    $resolvedFfmpeg = ResolveWindowsFfmpegPath -AllowInstall:$AllowInstall
    if ([string]::IsNullOrWhiteSpace($resolvedFfmpeg) -or -not (Test-Path -LiteralPath $resolvedFfmpeg)) {
        LogLine "DrumSep verify could not resolve FFmpeg"
        return "ffmpeg_missing"
    }
    LogProgress ("DrumSep verify using FFmpeg: " + $resolvedFfmpeg)

    $verifyCode = @"
import importlib
import importlib.metadata as metadata
import os
import sys

expected = {
    "audio-separator": "$drumsepAudioSeparatorVersion",
    "numpy": "$drumsepNumpyVersion",
    "torch": "$drumsepTorchVersion",
    "onnx": "$drumsepOnnxVersion",
    "onnxruntime": "$drumsepOnnxRuntimeVersion",
    "onnx2torch": "$drumsepOnnx2TorchVersion",
    "onnx2torch-py313": "$drumsepOnnx2TorchPy313Version",
    "numba": "$drumsepNumbaVersion",
    "torchvision": "$drumsepTorchVisionVersion",
}
modules = ["audio_separator", "numpy", "torch", "onnx", "onnxruntime", "onnx2torch"]
errors = []
for module_name in modules:
    try:
        importlib.import_module(module_name)
    except Exception as exc:
        errors.append(f"import_failed:{module_name}:{type(exc).__name__}:{exc}")
for dist_name, wanted in expected.items():
    try:
        found = metadata.version(dist_name).split("+", 1)[0]
    except Exception as exc:
        errors.append(f"version_missing:{dist_name}:{type(exc).__name__}:{exc}")
        continue
    if found != wanted:
        errors.append(f"version_mismatch:{dist_name}:expected={wanted}:found={found}")
if errors:
    print("DRUMSEP_VERIFY broken " + ";".join(errors))
    raise SystemExit(1)
import torch
torch.cuda.is_available = lambda: False
from audio_separator.separator import Separator
sep = Separator(model_file_dir=$(ConvertTo-PythonLiteral $modelDir), output_dir=".", output_format="wav")
sep.load_model("$drumsepModelFileName")
print("DRUMSEP_VERIFY ok")
"@
    InvokeWithResolvedFfmpegEnvironment $resolvedFfmpeg {
        RunHidden $PythonPath @("-c", $verifyCode) "Verify DrumSep runtime" | Out-Null
    } | Out-Null
    if ($LASTEXITCODE -eq 0) { return "ok" }
    if ($LASTEXITCODE -eq 9009) { return "ffmpeg_missing" }
    return "verify_failed"
}

function VerifyDrumsepCpuLoad([string]$PythonPath) {
    # CPU use of a GPU DrumSep runtime: the pinned model must load on the CPU.
    if (-not (Test-Path -LiteralPath $PythonPath)) { return "python_missing" }
    $modelDir = GetDrumsepModelDir
    $resolvedFfmpeg = ResolveWindowsFfmpegPath
    if ([string]::IsNullOrWhiteSpace($resolvedFfmpeg)) { return "verify_failed" }
    $code = @"
from audio_separator.separator import Separator
sep = Separator(model_file_dir=$(ConvertTo-PythonLiteral $modelDir), output_dir=".", output_format="wav")
sep.load_model("$drumsepModelFileName")
"@
    InvokeWithResolvedFfmpegEnvironment $resolvedFfmpeg {
        RunHidden $PythonPath @("-c", $code) "Verify DrumSep CPU use" | Out-Null
    } | Out-Null
    if ($LASTEXITCODE -eq 0) { return "ok" }
    return "verify_failed"
}

function VerifyDrumsepDirectmlRuntime([string]$PythonPath, [switch]$AllowInstall) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return "python_missing" }
    if (-not (Test-Path -LiteralPath $PythonPath)) { return "python_missing" }

    $modelDir = GetDrumsepModelDir
    $modelFile = GetDrumsepModelFilePath
    $modelYaml = GetDrumsepModelYamlPath
    if (-not (Test-Path -LiteralPath $modelFile) -or -not (Test-Path -LiteralPath $modelYaml)) {
        return "model_missing"
    }

    $resolvedFfmpeg = ResolveWindowsFfmpegPath -AllowInstall:$AllowInstall
    if ([string]::IsNullOrWhiteSpace($resolvedFfmpeg) -or -not (Test-Path -LiteralPath $resolvedFfmpeg)) {
        LogLine "DrumSep DirectML verify could not resolve FFmpeg"
        return "ffmpeg_missing"
    }
    LogProgress ("DrumSep DirectML verify using FFmpeg: " + $resolvedFfmpeg)

    $verifyCode = @"
import importlib
import importlib.metadata as metadata
import inspect
import torch
import torch.nn.functional as F

expected = {
    "audio-separator": "$drumsepAudioSeparatorVersion",
    "torch": "$torchVersion",
    "torchvision": "$torchVisionVersion",
    "torch-directml": "$torchDirectMlVersion",
    "onnxruntime-directml": "$onnxRuntimeDirectMlVersion",
    "samplerate": "$drumsepDirectMlSamplerateVersion",
}
modules = ["audio_separator", "numpy", "torch", "torch_directml", "onnxruntime", "onnx2torch", "librosa", "samplerate", "soundfile"]
errors = []
for module_name in modules:
    try:
        importlib.import_module(module_name)
    except Exception as exc:
        errors.append(f"import_failed:{module_name}:{type(exc).__name__}:{exc}")
for dist_name, wanted in expected.items():
    try:
        found = metadata.version(dist_name).split("+", 1)[0]
    except Exception as exc:
        errors.append(f"version_missing:{dist_name}:{type(exc).__name__}:{exc}")
        continue
    if found != wanted:
        errors.append(f"version_mismatch:{dist_name}:expected={wanted}:found={found}")
if errors:
    print("DRUMSEP_DIRECTML_VERIFY broken " + ";".join(errors))
    raise SystemExit(1)
import torch_directml
device = torch_directml.device()
device_count = int(torch_directml.device_count())
if device_count <= 0:
    print("DRUMSEP_DIRECTML_VERIFY directml_device_count=0")
    raise SystemExit(2)
try:
    x = torch.ones((1, 1, 8, 8), dtype=torch.float32, device=device)
except Exception as exc:
    print(f"DRUMSEP_DIRECTML_VERIFY directml_tensor_failed:{type(exc).__name__}:{exc}")
    raise SystemExit(3)
try:
    weight = torch.ones((1, 1, 3, 3), dtype=torch.float32, device=device)
    y = F.conv2d(x, weight)
    _ = float(y.detach().cpu().sum().item())
except Exception as exc:
    print(f"DRUMSEP_DIRECTML_VERIFY directml_conv_failed:{type(exc).__name__}:{exc}")
    raise SystemExit(4)
import onnxruntime as ort
providers = ort.get_available_providers() or []
if "DmlExecutionProvider" not in providers:
    print("DRUMSEP_DIRECTML_VERIFY dml_provider_missing providers=" + ",".join(str(x) for x in providers))
    raise SystemExit(5)
from audio_separator.separator import Separator
sep_kwargs = {"model_file_dir": $(ConvertTo-PythonLiteral $modelDir), "output_dir": ".", "output_format": "wav"}
# Configure DirectML at construction where the installed audio-separator build
# supports it, so this probe does not log a CPU-mode status for a run that is
# verifying the DirectML runtime. Detected by introspection: older builds
# without the flag keep their previous behaviour.
if "use_directml" in inspect.signature(Separator.__init__).parameters:
    sep_kwargs["use_directml"] = True
    directml_init_mode = "native"
else:
    directml_init_mode = "legacy"
sep = Separator(**sep_kwargs)
sep.load_model("$drumsepModelFileName")
print("DRUMSEP_DIRECTML_VERIFY directml_init_mode=" + directml_init_mode)
print("DRUMSEP_DIRECTML_VERIFY ok device=" + str(device) + " provider=DmlExecutionProvider")
"@
    InvokeWithResolvedFfmpegEnvironment $resolvedFfmpeg {
        RunHidden $PythonPath @("-c", $verifyCode) "Verify DrumSep DirectML runtime" | Out-Null
    } | Out-Null
    if ($LASTEXITCODE -eq 0) { return "ok" }
    if ($LASTEXITCODE -eq 2) { return "torch_directml_no_device" }
    if ($LASTEXITCODE -eq 3) { return "directml_tensor_failed" }
    if ($LASTEXITCODE -eq 4) { return "directml_conv_failed" }
    if ($LASTEXITCODE -eq 5) { return "dml_provider_missing" }
    if ($LASTEXITCODE -eq 9009) { return "ffmpeg_missing" }
    return "verify_failed"
}

function VerifyDrumsepCudaRuntime([string]$PythonPath, [switch]$AllowInstall) {
    if ([string]::IsNullOrWhiteSpace($PythonPath)) { return @{ Status = "python_missing"; Probe = @{}; FfmpegPath = "" } }
    if (-not (Test-Path -LiteralPath $PythonPath)) { return @{ Status = "python_missing"; Probe = @{}; FfmpegPath = "" } }

    $modelDir = GetDrumsepModelDir
    $modelFile = GetDrumsepModelFilePath
    $modelYaml = GetDrumsepModelYamlPath
    if (-not (Test-Path -LiteralPath $modelFile) -or -not (Test-Path -LiteralPath $modelYaml)) {
        return @{ Status = "model_missing"; Probe = @{}; FfmpegPath = "" }
    }

    $resolvedFfmpeg = ResolveWindowsFfmpegPath -AllowInstall:$AllowInstall
    if ([string]::IsNullOrWhiteSpace($resolvedFfmpeg) -or -not (Test-Path -LiteralPath $resolvedFfmpeg)) {
        LogLine "DrumSep CUDA verify could not resolve FFmpeg"
        return @{ Status = "ffmpeg_missing"; Probe = @{}; FfmpegPath = "" }
    }
    LogProgress ("DrumSep CUDA verify using FFmpeg: " + $resolvedFfmpeg)
    $resultPath = Join-Path $RuntimeBase "state\\drumsep_cuda_verify.json"
    if (Test-Path -LiteralPath $resultPath) {
        Remove-Item -LiteralPath $resultPath -Force -ErrorAction SilentlyContinue
    }

    $verifyCode = @"
import importlib
import importlib.metadata as metadata
import json
from pathlib import Path
import onnxruntime as ort
import torch
from audio_separator.separator import Separator

def exact_cuda_package_version(found, wanted):
    return str(found or "").strip().lower() == str(wanted or "").strip().lower()

expected = {
    "audio-separator": "$drumsepAudioSeparatorVersion",
    "torch": "$torchCudaVersion$torchCudaSuffix",
    "torchvision": "$torchVisionCudaVersion$torchCudaSuffix",
    "torchaudio": "$torchAudioCudaVersion$torchCudaSuffix",
    "onnxruntime-gpu": "$onnxRuntimeGpuVersion",
}
modules = ["audio_separator", "torch", "torchvision", "torchaudio", "onnxruntime"]
errors = []
for module_name in modules:
    try:
        importlib.import_module(module_name)
    except Exception as exc:
        errors.append(f"import_failed:{module_name}:{type(exc).__name__}:{exc}")
for dist_name, wanted in expected.items():
    try:
        found = metadata.version(dist_name)
    except Exception as exc:
        errors.append(f"version_missing:{dist_name}:{type(exc).__name__}:{exc}")
        continue
    if not exact_cuda_package_version(found, wanted):
        errors.append(f"version_mismatch:{dist_name}:expected={wanted}:found={found}")
providers = [str(item) for item in (ort.get_available_providers() or [])]
if not bool(torch.cuda.is_available()):
    errors.append("torch_cuda_unavailable")
cuda_device_name = ""
cuda_device_id = ""
if bool(torch.cuda.is_available()):
    cuda_device_name = str(torch.cuda.get_device_name(0))
    cuda_device_id = "cuda:0"
    tensor = torch.ones((1, 1, 8, 8), dtype=torch.float32, device="cuda:0")
    weight = torch.ones((1, 1, 3, 3), dtype=torch.float32, device="cuda:0")
    out = torch.nn.functional.conv2d(tensor, weight)
    torch.cuda.synchronize()
    _ = float(out.detach().cpu().sum().item())
if "CUDAExecutionProvider" not in providers:
    errors.append("cuda_provider_missing")
sep = Separator(model_file_dir=$(ConvertTo-PythonLiteral $modelDir), output_dir=".", output_format="wav")
sep.load_model("$drumsepModelFileName")
payload = {
    "status": "ok" if not errors else "verify_failed",
    "DRUMSEP_CUDA_AUDIO_SEPARATOR_VERSION": metadata.version("audio-separator"),
    "DRUMSEP_CUDA_TORCH_VERSION": metadata.version("torch"),
    "DRUMSEP_CUDA_TORCHVISION_VERSION": metadata.version("torchvision"),
    "DRUMSEP_CUDA_TORCHAUDIO_VERSION": metadata.version("torchaudio"),
    "DRUMSEP_CUDA_ONNXRUNTIME_GPU_VERSION": metadata.version("onnxruntime-gpu"),
    "TORCH_CUDA_STATUS": "ok" if bool(torch.cuda.is_available()) else "error",
    "ORT_CUDA_PROVIDER": "ok" if "CUDAExecutionProvider" in providers else "error",
    "CUDA_DEVICE": cuda_device_name,
    "CUDA_DEVICE_ID": cuda_device_id,
    "ORT_AVAILABLE_PROVIDERS": ",".join(providers),
    "FFMPEG_STATUS": "ok",
    "errors": errors,
}
Path($(ConvertTo-PythonLiteral $resultPath)).write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
if errors:
    print("DRUMSEP_CUDA_VERIFY broken " + ";".join(errors))
    raise SystemExit(1)
print("DRUMSEP_CUDA_VERIFY ok device=" + cuda_device_name + " provider=CUDAExecutionProvider")
"@
    InvokeWithResolvedFfmpegEnvironment $resolvedFfmpeg {
        RunHidden $PythonPath @("-c", $verifyCode) "Verify DrumSep CUDA runtime" | Out-Null
    } | Out-Null
    $probe = @{}
    if (Test-Path -LiteralPath $resultPath) {
        try {
            $probe = Get-Content -LiteralPath $resultPath -Encoding UTF8 -Raw | ConvertFrom-Json -AsHashtable
        } catch {
            $probe = @{}
        }
    }
    $status = if ($LASTEXITCODE -eq 0) { "ok" } elseif ($LASTEXITCODE -eq 9009) { "ffmpeg_missing" } else { "verify_failed" }
    return @{ Status = $status; Probe = $probe; FfmpegPath = $resolvedFfmpeg }
}

function InstallDrumsepRuntime([string]$BasePythonPath) {
    $drumsepPython = GetDrumsepRuntimePythonPath
    $modelDir = GetDrumsepModelDir

    WriteDrumsepState "running" "missing" "creating_venv"
    LogProgress ("DrumSep runtime path: " + (Join-Path $RuntimeBase ".venv-drumsep"))
    Remove-RuntimeTree (Join-Path $RuntimeBase ".venv-drumsep")
    RunHidden $BasePythonPath @("-m", "venv", (Join-Path $RuntimeBase ".venv-drumsep")) "Create DrumSep virtual environment" | Out-Null
    if (-not (Test-Path -LiteralPath $drumsepPython)) {
        WriteDrumsepState "install_failed" "missing" "venv_create_failed"
        return $false
    }

    WriteDrumsepState "running" "missing" "pip_upgrade"
    InstallWithPip $drumsepPython @("--upgrade", "pip", "setuptools", "wheel") "Upgrade DrumSep pip"
    if ($LASTEXITCODE -ne 0) {
        WriteDrumsepState "install_failed" "missing" "pip_upgrade_failed"
        return $false
    }

    WriteDrumsepState "running" "missing" "package_install"
    $drumsepCpuInstallArgs = @(
        "--upgrade",
        "audio-separator==$drumsepAudioSeparatorVersion",
        "numpy==$drumsepNumpyVersion",
        "onnxruntime==$drumsepOnnxRuntimeVersion",
        "onnx==$drumsepOnnxVersion",
        "onnx2torch==$drumsepOnnx2TorchVersion",
        "onnx2torch-py313==$drumsepOnnx2TorchPy313Version",
        "torch==$drumsepTorchVersion",
        "torchvision==$drumsepTorchVisionVersion",
        "llvmlite==$drumsepLlvmliteVersion",
        "numba==$drumsepNumbaVersion",
        "librosa==$drumsepLibrosaVersion"
    )
    $installOk = $false
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Installing bundled Kit Split runtime..."
        $installOk = InstallBundledDrumsepPackages $drumsepPython $drumsepCpuInstallArgs "Installing bundled Kit Split runtime..."
    } else {
        $installOk = InstallWithPipAllowOnlineFallback $drumsepPython $drumsepCpuInstallArgs "Install DrumSep packages"
    }
    if (-not $installOk) {
        WriteDrumsepState "install_failed" "missing" "package_install_failed"
        return $false
    }

    WriteDrumsepState "running" "missing" "model_download"
    if (-not (EnsureDrumsepAssets $modelDir)) {
        WriteDrumsepState "install_failed" "missing" (DrumsepAssetFailureStatusDetail)
        return $false
    }

    WriteDrumsepState "running" "ok" "verify_runtime"
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Verifying bundled Kit Split runtime..."
    }
    $verifyResult = VerifyDrumsepRuntime $drumsepPython -AllowInstall
    if ($verifyResult -ne "ok") {
        if ($verifyResult -eq "model_missing") {
            WriteDrumsepState "install_failed" "missing" "model_missing"
        } elseif ($verifyResult -eq "python_missing") {
            WriteDrumsepState "install_failed" "missing" "python_missing"
        } else {
            WriteDrumsepState "broken" "load_failed" "verify_failed"
        }
        return $false
    }

    WriteDrumsepState "ok" "ok" "ok"
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Kit Split ready."
    }
    return $true
}

function InstallDrumsepDirectmlRuntime([string]$BasePythonPath) {
    $drumsepPython = GetDrumsepDirectmlRuntimePythonPath
    $modelDir = GetDrumsepModelDir

    if (Test-Path -LiteralPath $drumsepPython) {
        WriteDrumsepDirectmlState "running" "missing" "verify_existing_runtime"
        LogProgress "Verifying existing DrumSep DirectML runtime"
        if (EnsureDrumsepAssets $modelDir) {
            $existingVerifyResult = VerifyDrumsepDirectmlRuntime $drumsepPython -AllowInstall
            if ($existingVerifyResult -eq "ok") {
                WriteDrumsepDirectmlState "ok" "ok" "ok"
                LogProgress "Existing DrumSep DirectML runtime verified"
                return $true
            }
            LogLine ("Existing DrumSep DirectML runtime verify failed: " + $existingVerifyResult + "; rebuilding runtime")
        } else {
            LogLine "Existing DrumSep DirectML runtime assets could not be verified; rebuilding runtime"
        }
    }

    WriteDrumsepDirectmlState "running" "missing" "creating_venv"
    LogProgress ("DrumSep DirectML runtime path: " + (Join-Path $RuntimeBase ".venv-drumsep-directml"))
    Remove-RuntimeTree (Join-Path $RuntimeBase ".venv-drumsep-directml")
    RunHidden $BasePythonPath @("-m", "venv", (Join-Path $RuntimeBase ".venv-drumsep-directml")) "Create DrumSep DirectML virtual environment" | Out-Null
    if (-not (Test-Path -LiteralPath $drumsepPython)) {
        WriteDrumsepDirectmlState "install_failed" "missing" "venv_create_failed"
        return $false
    }

    WriteDrumsepDirectmlState "running" "missing" "pip_upgrade"
    InstallWithPip $drumsepPython @("--upgrade", "pip", "setuptools", "wheel") "Upgrade DrumSep DirectML pip"
    if ($LASTEXITCODE -ne 0) {
        WriteDrumsepDirectmlState "install_failed" "missing" "pip_upgrade_failed"
        return $false
    }

    WriteDrumsepDirectmlState "running" "missing" "package_install"
    $drumsepDirectmlInstallArgs = @(
        "--upgrade",
        "--prefer-binary",
        "-c", $directmlConstraints,
        "audio-separator==$drumsepAudioSeparatorVersion",
        "librosa==$drumsepDirectMlLibrosaVersion",
        "samplerate==$drumsepDirectMlSamplerateVersion",
        "soundfile==$drumsepDirectMlSoundFileVersion",
        "onnx==$drumsepOnnxVersion",
        "onnx2torch==$drumsepOnnx2TorchVersion",
        "torch==$torchVersion",
        "torchvision==$torchVisionVersion",
        "torch-directml==$torchDirectMlVersion",
        "onnxruntime-directml==$onnxRuntimeDirectMlVersion"
    )
    $installOk = $false
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Installing bundled Kit Split runtime..."
        $installOk = InstallBundledDrumsepPackages $drumsepPython $drumsepDirectmlInstallArgs "Installing bundled Kit Split runtime..."
    } else {
        $installOk = InstallWithPipAllowOnlineFallback $drumsepPython $drumsepDirectmlInstallArgs "Install DrumSep DirectML packages"
    }
    if (-not $installOk) {
        WriteDrumsepDirectmlState "install_failed" "missing" "package_install_failed"
        return $false
    }

    WriteDrumsepDirectmlState "running" "missing" "model_download"
    if (-not (EnsureDrumsepAssets $modelDir)) {
        WriteDrumsepDirectmlState "install_failed" "missing" (DrumsepAssetFailureStatusDetail)
        return $false
    }

    WriteDrumsepDirectmlState "running" "ok" "verify_runtime"
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Verifying bundled Kit Split runtime..."
    }
    $verifyResult = VerifyDrumsepDirectmlRuntime $drumsepPython -AllowInstall
    if ($verifyResult -ne "ok") {
        if ($verifyResult -eq "model_missing") {
            WriteDrumsepDirectmlState "error" "missing" "model_missing"
        } elseif ($verifyResult -eq "python_missing") {
            WriteDrumsepDirectmlState "error" "missing" "python_missing"
        } elseif ($verifyResult -eq "ffmpeg_missing") {
            WriteDrumsepDirectmlState "error" "ok" "ffmpeg_missing"
        } elseif ($verifyResult -eq "torch_directml_no_device") {
            WriteDrumsepDirectmlState "error" "ok" "torch_directml_no_device"
        } elseif ($verifyResult -eq "directml_tensor_failed") {
            WriteDrumsepDirectmlState "error" "ok" "directml_tensor_failed"
        } elseif ($verifyResult -eq "directml_conv_failed") {
            WriteDrumsepDirectmlState "error" "ok" "directml_conv_failed"
        } elseif ($verifyResult -eq "dml_provider_missing") {
            WriteDrumsepDirectmlState "error" "ok" "dml_provider_missing"
        } else {
            WriteDrumsepDirectmlState "error" "load_failed" "probe_failed:$verifyResult"
        }
        return $false
    }

    WriteDrumsepDirectmlState "ok" "ok" "ok"
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Kit Split ready."
    }
    return $true
}

function InstallDrumsepCudaRuntime([string]$BasePythonPath) {
    if (-not (TestWindowsCudaCapableHost)) {
        WriteDrumsepCudaState "error" "missing" "cuda_host_missing"
        return $false
    }

    $drumsepPython = GetDrumsepCudaRuntimePythonPath
    $modelDir = GetDrumsepModelDir

    if (Test-Path -LiteralPath $drumsepPython) {
        WriteDrumsepCudaState "running" "missing" "verify_existing_runtime"
        LogProgress "Verifying existing DrumSep CUDA runtime"
        if (EnsureDrumsepAssets $modelDir) {
            $existingVerify = VerifyDrumsepCudaRuntime $drumsepPython -AllowInstall
            if ($existingVerify.Status -eq "ok") {
                WriteDrumsepCudaState "ok" "ok" "ok" $existingVerify.Probe $existingVerify.FfmpegPath
                LogProgress "Existing DrumSep CUDA runtime verified"
                return $true
            }
            LogLine ("Existing DrumSep CUDA runtime verify failed: " + $existingVerify.Status + "; rebuilding runtime")
        } else {
            LogLine "Existing DrumSep CUDA runtime assets could not be verified; rebuilding runtime"
        }
    }

    WriteDrumsepCudaState "running" "missing" "creating_venv"
    LogProgress ("DrumSep CUDA runtime path: " + (Join-Path $RuntimeBase ".venv-drumsep-cuda"))
    Remove-RuntimeTree (Join-Path $RuntimeBase ".venv-drumsep-cuda")
    RunHidden $BasePythonPath @("-m", "venv", (Join-Path $RuntimeBase ".venv-drumsep-cuda")) "Create DrumSep CUDA virtual environment" | Out-Null
    if (-not (Test-Path -LiteralPath $drumsepPython)) {
        WriteDrumsepCudaState "error" "missing" "venv_create_failed"
        return $false
    }

    WriteDrumsepCudaState "running" "missing" "pip_upgrade"
    InstallWithPip $drumsepPython @("--upgrade", "pip", "setuptools", "wheel") "Upgrade DrumSep CUDA pip"
    if ($LASTEXITCODE -ne 0) {
        WriteDrumsepCudaState "error" "missing" "pip_upgrade_failed"
        return $false
    }

    WriteDrumsepCudaState "running" "missing" "package_install"
    $drumsepCudaInstallArgs = @(
        "--upgrade",
        "--prefer-binary",
        "audio-separator==$drumsepAudioSeparatorVersion",
        "torch==$torchCudaVersion$torchCudaSuffix",
        "torchvision==$torchVisionCudaVersion$torchCudaSuffix",
        "torchaudio==$torchAudioCudaVersion$torchCudaSuffix",
        "onnxruntime-gpu==$onnxRuntimeGpuVersion",
        "librosa==$drumsepLibrosaVersion"
    )
    $installOk = $false
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Installing bundled Kit Split runtime..."
        $installOk = InstallBundledDrumsepPackages $drumsepPython $drumsepCudaInstallArgs "Installing bundled Kit Split runtime..."
    } else {
        $drumsepCudaInstallArgs = @(
            "--upgrade",
            "--prefer-binary",
            "--extra-index-url", $pytorchCudaIndex,
            "audio-separator==$drumsepAudioSeparatorVersion",
            "torch==$torchCudaVersion$torchCudaSuffix",
            "torchvision==$torchVisionCudaVersion$torchCudaSuffix",
            "torchaudio==$torchAudioCudaVersion$torchCudaSuffix",
            "onnxruntime-gpu==$onnxRuntimeGpuVersion",
            "librosa==$drumsepLibrosaVersion"
        )
        $installOk = InstallWithPipAllowOnlineFallback $drumsepPython $drumsepCudaInstallArgs "Install DrumSep CUDA packages"
    }
    if (-not $installOk) {
        WriteDrumsepCudaState "error" "missing" "package_install_failed"
        return $false
    }

    WriteDrumsepCudaState "running" "missing" "model_download"
    if (-not (EnsureDrumsepAssets $modelDir)) {
        WriteDrumsepCudaState "error" "missing" (DrumsepAssetFailureStatusDetail)
        return $false
    }

    WriteDrumsepCudaState "running" "ok" "verify_runtime"
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Verifying bundled Kit Split runtime..."
    }
    $verifyResult = VerifyDrumsepCudaRuntime $drumsepPython -AllowInstall
    if ($verifyResult.Status -ne "ok") {
        WriteDrumsepCudaState "error" "ok" ("probe_failed:" + $verifyResult.Status) $verifyResult.Probe $verifyResult.FfmpegPath
        return $false
    }

    WriteDrumsepCudaState "ok" "ok" "ok" $verifyResult.Probe $verifyResult.FfmpegPath
    if ($offlineBundledAllmodelsMode) {
        LogProgress "Kit Split ready."
    }
    return $true
}

$candidates = @()
if ($env:CONDA_PREFIX) {
    $candidates += (Join-Path $env:CONDA_PREFIX "python.exe")
}
$localAppData = $env:LOCALAPPDATA
$programFiles = $env:ProgramFiles
$programFilesX86 = ${env:ProgramFiles(x86)}
if (-not $programFilesX86) { $programFilesX86 = "C:\\Program Files (x86)" }

$candidates += $venvPy
$candidates += (Join-Path $RuntimeBase ".venv-gpu\\Scripts\\python.exe")
$candidates += (Join-Path $localAppData "Programs\\Python\\Python311\\python.exe")
$candidates += (Join-Path $localAppData "Programs\\Python\\Python312\\python.exe")
$candidates += (Join-Path $localAppData "Programs\\Python\\Python310\\python.exe")
$candidates += (Join-Path $programFiles "Python311\\python.exe")
$candidates += (Join-Path $programFiles "Python310\\python.exe")
$candidates += (Join-Path $programFilesX86 "Python311\\python.exe")
$candidates += (Join-Path $programFilesX86 "Python310\\python.exe")

if ($Mode -eq "drumsep-runtime" -or $Mode -eq "drumsep-cuda-runtime" -or $Mode -eq "drumsep-directml-runtime") {
    $isCudaDrumsepRuntime = ($Mode -eq "drumsep-cuda-runtime")
    $isDirectmlDrumsepRuntime = ($Mode -eq "drumsep-directml-runtime")
    $runtimeLabel = "Kit Split runtime"
    $bootstrapReason = "drumsep_runtime_bootstrap"
    if ($isCudaDrumsepRuntime) {
        $runtimeLabel = "Kit Split CUDA runtime"
        $bootstrapReason = "drumsep_cuda_runtime_bootstrap"
    }
    if ($isDirectmlDrumsepRuntime) {
        $runtimeLabel = "Kit Split DirectML runtime"
        $bootstrapReason = "drumsep_directml_runtime_bootstrap"
    }
    WriteBootstrapGuard "running" $bootstrapReason
    if (-not (TestRuntimeWritable $RuntimeBase)) {
        LogLine ("Runtime base is not writable: " + $RuntimeBase)
        if ($isDirectmlDrumsepRuntime) {
            WriteDrumsepDirectmlState "error" "missing" "runtime_write_test_failed"
        } elseif ($isCudaDrumsepRuntime) {
            WriteDrumsepCudaState "error" "missing" "runtime_write_test_failed"
        } else {
            WriteDrumsepState "install_failed" "missing" "runtime_write_test_failed"
        }
        WriteBootstrapGuard "failed" "runtime_write_test_failed"
        exit 1
    }
    if (-not (TestRuntimeWritable (Join-Path $RuntimeBase "state"))) {
        LogLine ("Runtime state directory is not writable: " + (Join-Path $RuntimeBase "state"))
        if ($isDirectmlDrumsepRuntime) {
            WriteDrumsepDirectmlState "error" "missing" "runtime_write_test_failed"
        } elseif ($isCudaDrumsepRuntime) {
            WriteDrumsepCudaState "error" "missing" "runtime_write_test_failed"
        } else {
            WriteDrumsepState "install_failed" "missing" "runtime_write_test_failed"
        }
        WriteBootstrapGuard "failed" "runtime_write_test_failed"
        exit 1
    }
    if (-not (TestRuntimeWritable (Join-Path $RuntimeBase "logs"))) {
        LogLine ("Runtime logs directory is not writable: " + (Join-Path $RuntimeBase "logs"))
        if ($isDirectmlDrumsepRuntime) {
            WriteDrumsepDirectmlState "error" "missing" "runtime_write_test_failed"
        } elseif ($isCudaDrumsepRuntime) {
            WriteDrumsepCudaState "error" "missing" "runtime_write_test_failed"
        } else {
            WriteDrumsepState "install_failed" "missing" "runtime_write_test_failed"
        }
        WriteBootstrapGuard "failed" "runtime_write_test_failed"
        exit 1
    }

    LogProgress ("Preparing " + $runtimeLabel)
    $basePython = ResolveSupportedWindowsPython $candidates
    if (-not $basePython) {
        if ($isDirectmlDrumsepRuntime) {
            WriteDrumsepDirectmlState "error" "missing" "python_missing"
        } elseif ($isCudaDrumsepRuntime) {
            WriteDrumsepCudaState "error" "missing" "python_missing"
        } else {
            WriteDrumsepState "install_failed" "missing" "python_missing"
        }
        WriteBootstrapGuard "failed" "python_missing"
        exit 1
    }

    $runtimeInstalled = $false
    if ($isCudaDrumsepRuntime) {
        $runtimeInstalled = InstallDrumsepCudaRuntime $basePython
    } elseif ($isDirectmlDrumsepRuntime) {
        $runtimeInstalled = InstallDrumsepDirectmlRuntime $basePython
    } else {
        $runtimeInstalled = InstallDrumsepRuntime $basePython
    }
    if (-not $runtimeInstalled) {
        $installFailedReason = "drumsep_runtime_install_failed"
        if ($isCudaDrumsepRuntime) {
            $installFailedReason = "drumsep_cuda_runtime_install_failed"
        } elseif ($isDirectmlDrumsepRuntime) {
            $installFailedReason = "drumsep_directml_runtime_install_failed"
        }
        WriteBootstrapGuard "failed" $installFailedReason
        exit 1
    }

    WriteBootstrapGuard "ok" "completed"
    LogProgress ($runtimeLabel + " install finished")
    exit 0
}

if ($Mode -eq "ensure-python") {
    # A base interpreter outside this runtime, used to run Component Setup. An
    # existing runtime's own comes first: processing checks the DrumSep receipts
    # from inside .venv, and file stamps differ between Python versions.
    $baseCandidates = @(@(Get-RuntimeBasePython $RuntimeBase) + $candidates |
        Where-Object { $_ -and -not $_.StartsWith((Join-Path $RuntimeBase ""), [StringComparison]::OrdinalIgnoreCase) })
    # This mode runs on every installer run, so the installer learns of a missing runtime here.
    LogVisualCppRuntimeStatus
    LogVisualCppFileStatus
    if ($script:VcppRuntimeStatus) { Write-Host ("STEMWERK_VCPP=" + $script:VcppRuntimeStatus) }
    $found = ResolveSupportedWindowsPython $baseCandidates
    if (-not $found) { $found = InstallPythonDirect }
    if ($found -and (TestSupportedPython $found)) {
        Write-Verdict $found
        exit 0
    }
    Write-Verdict "python_missing"
    exit 1
}

if ($Mode -eq "ensure-ffmpeg") {
    # Setup prepares FFmpeg in the same step as Python, before any component.
    if (ResolveWindowsFfmpegPath -AllowInstall) {
        Write-Verdict "ok"
        exit 0
    }
    Write-Verdict "ffmpeg_missing"
    exit 1
}

if ($Mode -eq "measure-footprint") {
    # Record the size of the whole installation after every component is in place.
    if (-not (Test-Path -LiteralPath $StateFile)) {
        Write-Verdict "footprint_unavailable"
        exit 1
    }
    # Earlier figures describe a partial installation; never leave them behind.
    $lines = @(Get-Content -LiteralPath $StateFile -Encoding UTF8 | Where-Object { $_ -notmatch '^(INSTALLED_(SCRIPTS|RUNTIME|MODELS|TOTAL)_BYTES|STEMWERK_SETUP_VERSION)=' })
    # The version that set up this runtime, from the VERSION file installed beside this script.
    $setupVersion = Get-Content -LiteralPath (Join-Path $scriptRoot "VERSION") -TotalCount 1 -ErrorAction SilentlyContinue
    if ($setupVersion) { $lines += "STEMWERK_SETUP_VERSION=" + $setupVersion.Trim() }
    $footprint = Measure-StemwerkInstalledFootprint $scriptRoot $RuntimeBase
    if ($null -ne $footprint) {
        $lines += "INSTALLED_SCRIPTS_BYTES=$($footprint.ScriptsBytes)"
        $lines += "INSTALLED_RUNTIME_BYTES=$($footprint.RuntimeBytes)"
        # A custom model folder may be shared with other tools, so neither its
        # size nor a total that would silently leave it out is reported.
        $defaultModels = Join-NormalizedWindowsPath $RuntimeBase @("models")
        if ((Normalize-WindowsPath (GetDrumsepModelDir)) -ieq $defaultModels) {
            $lines += "INSTALLED_MODELS_BYTES=$($footprint.ModelsBytes)"
            $lines += "INSTALLED_TOTAL_BYTES=$($footprint.TotalBytes)"
        }
    }
    [IO.File]::WriteAllLines($StateFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
    if ($null -eq $footprint) {
        Write-Verdict "footprint_unavailable"
        exit 1
    }
    Write-Verdict "ok"
    exit 0
}

if ($Mode -eq "drumsep-verify-only") {
    # Verify an existing DrumSep runtime. Never installs or repairs.
    $source = if ($DrumsepSource) { $DrumsepSource } else { $ComponentBackend }
    $sourcePaths = @{
        "cpu" = (GetDrumsepRuntimePythonPath)
        "directml" = (GetDrumsepDirectmlRuntimePythonPath)
        "cuda" = (GetDrumsepCudaRuntimePythonPath)
    }
    if (-not $sourcePaths.ContainsKey($source)) {
        Write-Verdict "verify_failed"
        exit 1
    }
    $sourcePython = $sourcePaths[$source]
    [void](EnsureSharedModelDownloadChecks (GetDrumsepModelDir))
    if ($ComponentBackend -eq $source) {
        $result = switch ($source) {
            "directml" { VerifyDrumsepDirectmlRuntime $sourcePython }
            "cuda" { (VerifyDrumsepCudaRuntime $sourcePython).Status }
            default { VerifyDrumsepRuntime $sourcePython }
        }
        $state = if ($result -eq "ok") { "ok" } else { "error" }
        $reason = if ($result -eq "ok") { "ok" } else { [string]$result }
        switch ($source) {
            "directml" { WriteDrumsepDirectmlState $state "ok" $reason }
            "cuda" { WriteDrumsepCudaState $state "ok" $reason }
            default { WriteDrumsepState $state "ok" $reason }
        }
    } elseif ($ComponentBackend -eq "cpu") {
        $result = VerifyDrumsepCpuLoad $sourcePython
    } else {
        $result = "verify_failed"
    }
    Write-Verdict ([string]$result)
    if ($result -ne "ok") { exit 1 }
    if ($VerifyDrumsepCpu) { Write-Verdict ([string](VerifyDrumsepCpuLoad $sourcePython)) }
    exit 0
}

if ($Mode -eq "ready-to-go-verify") {
    RunReadyToGoVerifyOnly
}

$componentMode = ($Mode -eq "component-main")

Step "step_1_runtime" "runtime initialization"
LogProgress "Runtime directories prepared"
WriteBootstrapGuard "running" "bootstrap_running"
if (-not (TestRuntimeWritable $RuntimeBase)) {
    LogLine ("Runtime base is not writable: " + $RuntimeBase)
    Set-Status "deps_failed" "runtime_write_test_failed"
    WriteBootstrapGuard "failed" "runtime_write_test_failed"
    exit 1
}
if (-not (TestRuntimeWritable (Join-Path $RuntimeBase "state"))) {
    LogLine ("Runtime state directory is not writable: " + (Join-Path $RuntimeBase "state"))
    Set-Status "deps_failed" "runtime_write_test_failed"
    WriteBootstrapGuard "failed" "runtime_write_test_failed"
    exit 1
}
if (-not (TestRuntimeWritable (Join-Path $RuntimeBase "logs"))) {
    LogLine ("Runtime logs directory is not writable: " + (Join-Path $RuntimeBase "logs"))
    Set-Status "deps_failed" "runtime_write_test_failed"
    WriteBootstrapGuard "failed" "runtime_write_test_failed"
    exit 1
}
LogProgress ("Runtime write test passed: " + $RuntimeBase)
LogExecutionPolicyStatus
LogVisualCppRuntimeStatus
LogVisualCppFileStatus

Step "step_2_python" "python + venv"
LogProgress "Looking for existing Python installations"
if ((Test-Path -LiteralPath $venvPy) -and -not (TestSupportedPython $venvPy)) {
    LogUnsupportedPython $venvPy
    LogProgress "Removing incompatible virtual environment"
    Remove-RuntimeTree (Join-Path $RuntimeBase ".venv")
}
foreach ($p in $candidates) {
    if ($p -and (Test-Path -LiteralPath $p) -and -not (IsWindowsStorePython $p)) {
        if (TestSupportedPython $p) {
            $python = $p
            break
        }
        LogUnsupportedPython $p
    }
}

if (-not $python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and -not (IsWindowsStorePython $cmd.Source)) {
        if (TestSupportedPython $cmd.Source) {
            $python = $cmd.Source
        } else {
            LogUnsupportedPython $cmd.Source
        }
    }
}

if ($python -and -not (TestSupportedPython $python)) {
    LogUnsupportedPython $python
    $python = $null
}

if (-not $python) {
    LogProgress "Python not found; attempting direct install"
    $python = InstallPythonDirect
    if ($python -and -not (TestSupportedPython $python)) {
        LogUnsupportedPython $python
        $python = $null
    }
}

LogProgress "Detecting GPU devices for backend selection"
try {
    $gpuNames = (Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name)
} catch {
    $gpuNames = @()
}
if (-not $gpuNames) { $gpuNames = @() }
$hasNvidia = ($gpuNames | Where-Object { $_ -match "NVIDIA" }) -ne $null
$hasAmd = ($gpuNames | Where-Object { $_ -match "AMD|Radeon" }) -ne $null
$hasIntel = ($gpuNames | Where-Object { $_ -match "Intel" }) -ne $null

$nvidiaSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($nvidiaSmi) {
    & $nvidiaSmi.Source -L | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $hasNvidia = $true
    }
}

if ($hasNvidia) {
    $profile = "windows-cuda"
    $backend = "cuda"
    $package = "audio-separator[gpu]==$audioSeparatorVersion"
    $coreExtra = "[gpu]"
} elseif ($hasAmd -or $hasIntel) {
    $profile = "windows-directml"
    $backend = "directml"
    $package = "audio-separator==$audioSeparatorVersion"
    $coreExtra = "[directml]"
}

if ($componentMode -and ($ComponentBackend -eq "cuda" -or $ComponentBackend -eq "directml")) {
    $backend = $ComponentBackend
    $profile = "windows-" + $ComponentBackend
    $coreExtra = if ($ComponentBackend -eq "cuda") { "[gpu]" } else { "[directml]" }
    $package = if ($ComponentBackend -eq "cuda") { "audio-separator[gpu]==$audioSeparatorVersion" } else { "audio-separator==$audioSeparatorVersion" }
}

if (-not $python) {
    Set-Status "missing_python" "python_install_failed"
} else {
    if (-not (Test-Path -LiteralPath $venvPy)) {
        LogProgress "Creating virtual environment"
        RunHidden $python @("-m","venv",(Join-Path $RuntimeBase ".venv")) "Create virtual environment" | Out-Null
        if (-not (Test-Path -LiteralPath $venvPy)) {
            Set-Status "venv_failed" "venv_create_failed"
        }
    }
    if (Test-Path -LiteralPath $venvPy) {
        $python = $venvPy
        $pipBootstrap = @("--upgrade", "pip", "setuptools", "wheel")
        InstallWithPip $python $pipBootstrap "Upgrade pip"
        if ($LASTEXITCODE -ne 0) {
            # Not fatal by itself: the import checks below decide whether the runtime works.
            LogLine "WARN: pip upgrade failed; continuing with the installed pip"
        }
    }
}

Step "step_3_ffmpeg" "ffmpeg detection/install"
LogProgress "Searching for FFmpeg"
$ffmpeg = ResolveWindowsFfmpegPath
if ($ffmpeg -and (Test-Path -LiteralPath $ffmpeg)) {
    $script:FfmpegSource = "existing"
    LogStatusDetail "FFmpeg already installed"
    LogProgress "FFMPEG_SOURCE=existing"
    LogProgress ("ffmpeg_existing_ok=" + $ffmpeg)
    LogProgress "ffmpeg_download_skipped=existing_ok"
} else {
    $ffmpeg = ResolveWindowsFfmpegPath -AllowInstall
}

if ($ffmpeg) {
    LogProgress ("FFmpeg ready: " + $ffmpeg)
    LogProgress ("ffprobe ready: " + $script:FfprobePath)
} else {
    Set-Status "missing_ffmpeg" "ffmpeg_install_failed"
}

Step "step_4_core" "stemwerk core packages"
if (Test-Path -LiteralPath $venvPy) {
    $python = $venvPy
    $coreTarget = ResolveCoreInstallTarget $coreExtra
    if (-not $coreTarget.Target) {
        LogLine "stemwerk-core source bundle is missing or incomplete."
        LogLine ("Expected bundle directory: " + $bundledCoreDir)
        LogLine "Required files: pyproject.toml, src\\stemwerk_core\\__init__.py, src\\stemwerk_core\\separator.py"
        LogLine "Recovery: re-run the Windows installer to repair or reinstall STEMwerk."
        if ($allowPypiCore) {
            LogLine "Note: STEMWERK_ALLOW_PYPI_CORE is ignored for release safety; bundled source is required."
        }
        Set-Status "deps_failed" "stemwerk_core_bundle_incomplete"
        WriteBootstrapGuard "failed" "stemwerk_core_bundle_incomplete"
        exit 1
    } else {
        $installTarget = $coreTarget.Target
        if ($coreTarget.SupportsExtras -and $coreExtra -ne "") {
            $installTarget = "$installTarget$coreExtra"
        }
        LogProgress ("Installing stemwerk-core from " + $coreTarget.Description)
        LogLine ("Installing stemwerk-core from " + $coreTarget.Description + ": " + $installTarget)
        InstallWithPip $python @(
            "--upgrade",
            "--force-reinstall",
            "--no-build-isolation",
            "-c",$baseConstraints,
            $installTarget
        ) "Install stemwerk-core"
        if ($LASTEXITCODE -ne 0 -and $coreExtra -ne "" -and $coreTarget.SupportsExtras) {
            LogLine "GPU/DirectML stemwerk-core install failed; falling back to CPU"
            $coreExtra = ""
            $profile = "windows-cpu"
            $backend = "cpu"
            $backendReason = "backend_install_failed"
            $installTarget = $coreTarget.Target
            LogLine ("Installing stemwerk-core from " + $coreTarget.Description + ": " + $installTarget)
            InstallWithPip $python @(
                "--upgrade",
                "--force-reinstall",
                "--no-build-isolation",
                "-c",$baseConstraints,
                $installTarget
            ) "Install stemwerk-core (CPU fallback)"
        }
        if ($LASTEXITCODE -ne 0) {
            Set-Status "deps_failed" "stemwerk_core_install_failed"
        }
    }

    # CUDA and DirectML both need their backend-specific torch stack proven
    # healthy (and repaired/reinstalled if stale or broken) BEFORE audio-separator's
    # own dependency install and torchaudio-matching step ever touches torch --
    # otherwise a broken CUDA install (e.g. package metadata present but the
    # native extension missing/corrupted) gets treated as "torch import failed,
    # cannot repair" by the audio-separator path and silently falls back to CPU
    # without ever reaching the real CUDA reinstall/repair logic below.
    if ($status -eq "ok" -and $backend -ne "cpu") {
        $requestedBackend = $backend
        if (-not (InstallBackendRuntime $python $requestedBackend)) {
            LogLine ("Backend runtime install failed for " + $requestedBackend + "; falling back to CPU")
            $profile = "windows-cpu"
            $backend = "cpu"
            $package = "audio-separator==$audioSeparatorVersion"
            $backendReason = "backend_runtime_install_failed"
        } elseif (-not (VerifyBackendRuntime $python $requestedBackend)) {
            LogLine ("Backend runtime verify failed for " + $requestedBackend + "; falling back to CPU")
            $profile = "windows-cpu"
            $backend = "cpu"
            $package = "audio-separator==$audioSeparatorVersion"
            $backendReason = "backend_runtime_verify_failed"
        }
    }

    $audioInstallResult = InstallAndVerifyAudioSeparator $python $backend $package "Install audio-separator"
    $audioSeparatorOk = ($audioInstallResult -eq "ok")
    if (-not $audioSeparatorOk) {
        if ($package -ne ("audio-separator==$audioSeparatorVersion")) {
            LogLine "GPU audio-separator install failed; falling back to CPU"
            $package = "audio-separator==$audioSeparatorVersion"
            $profile = "windows-cpu"
            $backend = "cpu"
            if (-not $backendReason) { $backendReason = "backend_install_failed" }
            $audioInstallResult = InstallAndVerifyAudioSeparator $python $backend $package "Install audio-separator (CPU fallback)"
            $audioSeparatorOk = ($audioInstallResult -eq "ok")
        }
        if (-not $audioSeparatorOk) {
            Set-Status "deps_failed" $audioInstallResult
        }
    }

    RunHidden $python @("-c","import stemwerk_core") "Verify stemwerk-core" | Out-Null
    $stemwerkCoreOk = ($LASTEXITCODE -eq 0)
    if ($LASTEXITCODE -ne 0) {
        Set-Status "deps_failed" "stemwerk_core_missing"
    }

    $readyModelDir = GetDrumsepModelDir
    $readyCoreStatus = VerifyCoreModelCache $readyModelDir
    $readyRuntime = if ($backend -eq "cuda") { "cuda" } elseif ($backend -eq "directml") { "directml" } else { "cpu" }
    $readyRuntimeStatus = "missing"
    $readyDrumsepModelStatus = "missing"
    $readyDetail = ""
    if ($componentMode) {
        # Component Setup provisions the models; only the shared index is needed here.
        if (-not (EnsureSharedModelDownloadChecks $readyModelDir)) {
            Set-Status "deps_failed" "download_checks_write_failed"
        }
    } elseif ($status -eq "ok") {
        if (-not (EnsureCoreModelCache $python $readyModelDir)) {
            Set-Status "deps_failed" "core_model_prefetch_failed"
        } else {
            $readyCoreStatus = VerifyCoreModelCache $readyModelDir
        }
    }
    if ($status -eq "ok" -and -not $componentMode) {
        Step "step_5_drumkit" "drum kit runtime and offline models"
        LogStatusDetail "Preparing Kit Split runtime and offline models. This can take several minutes..."
        $drumsepReadyOk = switch ($readyRuntime) {
            "cuda" { InstallDrumsepCudaRuntime $python }
            "directml" { InstallDrumsepDirectmlRuntime $python }
            default { InstallDrumsepRuntime $python }
        }
        if (-not $drumsepReadyOk) {
            Set-Status "deps_failed" "drumsep_ready_runtime_failed"
        }
    }
    $readyRuntimeState = GetReadyToGoRuntimeState $readyRuntime
    $readyRuntimeStatus = [string]$readyRuntimeState.RuntimeStatus
    $readyDrumsepModelStatus = [string]$readyRuntimeState.DrumsepModelStatus
    $readyDetail = [string]$readyRuntimeState.Detail
    if ($status -ne "ok" -and [string]::IsNullOrWhiteSpace($readyDetail)) {
        $readyDetail = $statusReason
    }
    $mainRuntimeStatus = if ($status -eq "ok") { "ok" } else { "broken" }
    [void](WriteReadyToGoState $readyRuntime $readyRuntimeStatus $readyDrumsepModelStatus $readyCoreStatus $readyDetail $mainRuntimeStatus)
} else {
    LogProgress "Skipping core install (Python venv unavailable)"
    [void](WriteReadyToGoState $backend "missing" "missing" (VerifyCoreModelCache (GetDrumsepModelDir)) "python_unavailable" "missing")
}

if ($RuntimeBase) {
    $capPath = Join-Path $RuntimeBase "state\\capabilities.env"
    $bootstrapStatusValue = $status
    $bootstrapReasonValue = $statusReason
    $verificationValue = if (($status -eq "ok") -and $audioSeparatorOk -and $stemwerkCoreOk -and $samplerateOk -and $torchAudioOk) { "ok" } else { "failed" }
    $audioSeparatorValue = if ($audioSeparatorOk) { "ok" } else { "missing" }
    $stemwerkCoreValue = if ($stemwerkCoreOk) { "ok" } else { "missing" }
    $samplerateValue = if ($samplerateOk) { "ok" } else { "not_checked" }
    $juliusValue = if ($juliusOk) { "ok" } else { "not_checked" }
    $pythonValue = if ($python) { $python } else { "" }
    $ffmpegValue = if ($ffmpeg) { $ffmpeg } else { "" }
    $wroteCapabilities = WriteCapabilities $capPath $profile $backend $backendReason $pythonValue $ffmpegValue $script:FfprobePath $RuntimeBase $bootstrapStatusValue $bootstrapReasonValue $verificationValue $audioSeparatorValue $stemwerkCoreValue $samplerateValue $juliusValue
    if (-not $wroteCapabilities) {
        Set-Status "deps_failed" "capabilities_write_failed"
    }
}

$installedFootprint = $null
if ($status -eq "ok") {
    LogStatusDetail "Calculating installed size..."
    $installedFootprint = Measure-StemwerkInstalledFootprint $scriptRoot $RuntimeBase
    if ($null -eq $installedFootprint) {
        LogLine "Installed footprint measurement unavailable; no size total will be reported."
    } else {
        LogProgress ("INSTALLED_SCRIPTS_BYTES=" + $installedFootprint.ScriptsBytes)
        LogProgress ("INSTALLED_RUNTIME_BYTES=" + $installedFootprint.RuntimeBytes)
        LogProgress ("INSTALLED_MODELS_BYTES=" + $installedFootprint.ModelsBytes)
        LogProgress ("INSTALLED_TOTAL_BYTES=" + $installedFootprint.TotalBytes)
    }
}

$lines = @()
$lines += "STATUS=$status"
$lines += "STATUS_REASON=$statusReason"
$lines += "PROFILE=$profile"
$lines += "BACKEND=$backend"
if ($backendReason) { $lines += "BACKEND_REASON=$backendReason" }
if ($python) { $lines += "PYTHON_PATH=$python" }
if (Test-Path -LiteralPath $venvPy) { $lines += "VENV_PYTHON=$venvPy" }
if ($ffmpeg) { $lines += "FFMPEG_PATH=$ffmpeg" }
if ($script:FfprobePath) { $lines += "FFPROBE_PATH=$script:FfprobePath" }
if ($script:FfmpegSource) { $lines += "FFMPEG_SOURCE=$script:FfmpegSource" }
if ($installerMode) { $lines += "INSTALLER=1" }
if ($RuntimeBase) { $lines += "RUNTIME_BASE=$RuntimeBase" }
if ($env:STEMWERK_PROVISIONING_ATTEMPT_ID) { $lines += "PROVISIONING_ATTEMPT_ID=$env:STEMWERK_PROVISIONING_ATTEMPT_ID" }
if ($null -ne $installedFootprint) {
    $lines += "INSTALLED_SCRIPTS_BYTES=$($installedFootprint.ScriptsBytes)"
    $lines += "INSTALLED_RUNTIME_BYTES=$($installedFootprint.RuntimeBytes)"
    $lines += "INSTALLED_MODELS_BYTES=$($installedFootprint.ModelsBytes)"
    $lines += "INSTALLED_TOTAL_BYTES=$($installedFootprint.TotalBytes)"
}

[IO.File]::WriteAllLines($StateFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))

if ($RuntimeBase) {
    $pidPath = Join-NormalizedWindowsPath $RuntimeBase @("state", "bootstrap.pid")
    Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue
    $guardStatus = if ($status -eq "ok") { "ok" } else { "failed" }
    $guardReason = if ($status -eq "ok") { "ok" } else { $statusReason }
    WriteBootstrapGuard $guardStatus $guardReason ""
}

if ($status -ne "ok") {
    exit 1
}
LogProgress "Bootstrap complete"
exit 0
