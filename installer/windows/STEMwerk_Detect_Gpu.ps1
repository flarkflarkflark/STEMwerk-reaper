# Tells Setup which device each component will use, before anything is downloaded
# and without Python. The rules are those of Component Setup
# (stemwerk_component_setup.py and stemwerk_core/devices.py):
#   NVIDIA card: Stem Split and Kit Split on it; Vocals HQ and Vocals De-Reverb with 6 GB or more.
#   AMD or Intel adapter: Stem Split and Kit Split on it through DirectML.
#   Vocals HQ and Vocals De-Reverb without NVIDIA: only a discrete Radeon RX with 12 GB or more.
# An empty value means the processor. OK=0 means Windows gave no reliable answer.
param(
    [Parameter(Mandatory = $true)][string]$OutFile,
    # Test input "name|bytes;name|bytes", used instead of asking Windows.
    [AllowEmptyString()][string]$TestAdapters
)

$ErrorActionPreference = "Stop"
# A card reports a little less than it is sold with, so the limit sits between 10 and 12 GB.
$plusMinimumBytes = 11GB
$plusNvidiaMinimumBytes = 5.5GB

function Get-DxgiMemory {
    # DXGI reports SIZE_T values: a 32-bit process would wrap them.
    if ([IntPtr]::Size -ne 8) { return @() }
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class StemwerkDxgi
{
    [DllImport("dxgi.dll")]
    static extern int CreateDXGIFactory1(ref Guid iid, out IntPtr factory);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct AdapterDesc
    {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Description;
        public uint VendorId, DeviceId, SubSysId, Revision;
        public UIntPtr DedicatedVideoMemory, DedicatedSystemMemory, SharedSystemMemory;
        public uint LuidLow;
        public int LuidHigh;
        public uint Flags;
    }

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int EnumAdapters1(IntPtr self, uint index, out IntPtr adapter);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int GetDesc1(IntPtr self, out AdapterDesc desc);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate uint ReleaseObject(IntPtr self);

    static Delegate Method(IntPtr obj, int index, Type type)
    {
        IntPtr table = Marshal.ReadIntPtr(obj);
        return Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(table, index * IntPtr.Size), type);
    }

    public static string[] Adapters()
    {
        List<string> found = new List<string>();
        Guid iid = new Guid("770aae78-f26f-4dba-a829-253c83d1b387");
        IntPtr factory;
        if (CreateDXGIFactory1(ref iid, out factory) != 0) return found.ToArray();
        try
        {
            EnumAdapters1 enumerate = (EnumAdapters1)Method(factory, 12, typeof(EnumAdapters1));
            for (uint index = 0; index < 64; index++)
            {
                IntPtr adapter;
                if (enumerate(factory, index, out adapter) != 0) break;
                try
                {
                    AdapterDesc desc;
                    GetDesc1 describe = (GetDesc1)Method(adapter, 10, typeof(GetDesc1));
                    if (describe(adapter, out desc) == 0)
                        found.Add(desc.Description + "|" + desc.DedicatedVideoMemory.ToUInt64());
                }
                finally { ((ReleaseObject)Method(adapter, 2, typeof(ReleaseObject)))(adapter); }
            }
        }
        finally { ((ReleaseObject)Method(factory, 2, typeof(ReleaseObject)))(factory); }
        return found.ToArray();
    }
}
'@
    return @([StemwerkDxgi]::Adapters())
}

# The same amount as the driver wrote it down, for when Add-Type cannot run: it needs csc.exe,
# and Setup could not start that on a computer with damaged Visual C++ files.
function Get-RegisteredMemory {
    $class = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    foreach ($key in Get-ChildItem -Path $class -ErrorAction SilentlyContinue) {
        $driver = Get-ItemProperty -LiteralPath $key.PSPath -ErrorAction SilentlyContinue
        $bytes = $driver."HardwareInformation.qwMemorySize"
        if ($driver.DriverDesc -and $bytes -is [long]) { "{0}|{1}" -f $driver.DriverDesc, [uint64]$bytes }
    }
}

function ConvertTo-Adapter {
    param([string[]]$Entries)
    foreach ($entry in $Entries) {
        $name, $bytes = $entry -split "\|", 2
        $name = ([string]$name).Split([char]0)[0].Trim()
        if ($name) { [pscustomobject]@{ Name = $name; Bytes = [uint64]("0" + [string]$bytes) } }
    }
}

# Cards that share a name can differ in memory, so the smallest counts.
function Get-AdapterMemory {
    param([string]$Name, [object[]]$Memory)
    $sizes = @($Memory | Where-Object { $_.Name -eq $Name } | ForEach-Object { $_.Bytes })
    if ($sizes.Count -eq 0) { return [uint64]0 }
    return [uint64](($sizes | Measure-Object -Minimum).Minimum)
}

$lines = @("OK=0")
try {
    if ($PSBoundParameters.ContainsKey("TestAdapters")) {
        $memory = @(ConvertTo-Adapter ($TestAdapters -split ";"))
        $names = @($memory | ForEach-Object { $_.Name })
    } else {
        $names = @(Get-CimInstance Win32_VideoController | ForEach-Object { ([string]$_.Name).Trim() } | Where-Object { $_ })
        $memory = @()
        try { $memory = @(ConvertTo-Adapter (Get-DxgiMemory)) } catch {
            $memory = @(ConvertTo-Adapter (Get-RegisteredMemory))
        }
    }

    $nvidia = @($names | Where-Object { $_ -match "\bnvidia\b" })
    $directml = @($names | Where-Object { $_ -notmatch "\bnvidia\b" -and $_ -match "\b(amd|radeon|intel)\b" })
    $plus = @($directml | Where-Object {
        $_ -match "\bradeon\s+rx\b" -and (Get-AdapterMemory $_ $memory) -ge $plusMinimumBytes
    })
    $stem = ""; $kit = ""; $vocals = ""
    if ($nvidia.Count -gt 0) {
        $stem = $nvidia[0]
        $kit = $stem
        $roomy = @($nvidia | Where-Object { (Get-AdapterMemory $_ $memory) -ge $plusNvidiaMinimumBytes })
        if ($roomy.Count -gt 0) { $vocals = $roomy[0] }
    } elseif ($directml.Count -gt 0) {
        # Name the card DirectML will most likely be given: a discrete Radeon first, Intel last.
        $preferred = @($plus) + @($directml | Where-Object { $_ -match "\bradeon\s+rx\b" }) +
            @($directml | Where-Object { $_ -match "\b(amd|radeon)\b" }) + @($directml)
        $stem = $preferred[0]
        $kit = $stem
        if ($plus.Count -gt 0) { $vocals = $plus[0] }
    }
    # Without any display adapter in the answer, Windows has told us nothing.
    if ($names.Count -gt 0) { $lines = @("OK=1", "STEM=$stem", "KIT=$kit", "VOCALS=$vocals") }
} catch {}

[System.IO.File]::WriteAllText($OutFile, (($lines -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
