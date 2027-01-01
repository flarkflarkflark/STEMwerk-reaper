-- STEMwerk_Devices.lua
-- Runtime device probing and capability cache helpers.

DEVICE_RUNTIME = DEVICE_RUNTIME or {}

local C = {}
local scriptDir = debug.getinfo(1, "S").source:match("@?(.*[/\\])") or ""
local systemHelper
local function directoryExists(path)
    if package.config:sub(1, 1) ~= "\\" then
        local f = io.open(path .. "/.", "r")
        if f then f:close(); return true end
        return false
    end
    systemHelper = systemHelper or dofile(scriptDir .. "STEMwerk_System.lua")
    return systemHelper.directoryExists(path)
end
local DEVICE_PROBE_CACHE_TTL_SECONDS = 600
local DEVICE_PROBE_CACHE_VERSION = "2"

function DEVICE_RUNTIME.configure(ctx)
    for k, v in pairs(ctx or {}) do
        C[k] = v
    end
end

function DEVICE_RUNTIME.runtimeDeviceSafeList()
    return {
        { id = "auto", name = "Auto", type = "auto", desc = "Automatically chooses the best available processing." },
        { id = "cpu", name = "CPU", type = "cpu", desc = "Force CPU processing (works everywhere; slower)." },
    }
end

local function deviceProbeCachePath()
    if type(C.getRuntimePaths) ~= "function" then return nil end
    local paths = C.getRuntimePaths()
    local stateDir = paths and paths.runtimeState or ""
    if stateDir == "" then return nil end
    return stateDir .. C.PATH_SEP .. "device_probe_cache.txt"
end

local function writeSuccessfulDeviceProbeCache(out, now)
    local path = deviceProbeCachePath()
    if not path or not out or out == "" then return false end
    local tmpPath = path .. ".tmp"
    local f = io.open(tmpPath, "w")
    if not f then return false end
    f:write("STEMWERK_DEVICE_PROBE_CACHE_VERSION=" .. DEVICE_PROBE_CACHE_VERSION .. "\n")
    f:write("STEMWERK_DEVICE_PROBE_CACHE_TIME=" .. tostring(now or os.time()) .. "\n")
    f:write("STEMWERK_DEVICE_PROBE_CACHE_PYTHON=" .. tostring(PYTHON_PATH or "") .. "\n")
    f:write("STEMWERK_DEVICE_PROBE_CACHE_SEPARATOR=" .. tostring(SEPARATOR_SCRIPT or "") .. "\n")
    f:write(out)
    if out:sub(-1) ~= "\n" then f:write("\n") end
    f:close()
    os.remove(path)
    local ok = os.rename(tmpPath, path)
    if not ok then os.remove(tmpPath) end
    return ok and true or false
end

local function readFreshDeviceProbeCache(now, allowExpired)
    local path = deviceProbeCachePath()
    if not path then return nil, "path_unavailable" end
    local f = io.open(path, "r")
    if not f then return nil, "missing" end
    local content = f:read("*a") or ""
    f:close()
    if content == "" then return nil, "empty" end

    local version = content:match("STEMWERK_DEVICE_PROBE_CACHE_VERSION=([^\r\n]+)")
    local cachedAt = tonumber(content:match("STEMWERK_DEVICE_PROBE_CACHE_TIME=(%d+)") or "")
    local cachedPython = content:match("STEMWERK_DEVICE_PROBE_CACHE_PYTHON=([^\r\n]*)") or ""
    local cachedSeparator = content:match("STEMWERK_DEVICE_PROBE_CACHE_SEPARATOR=([^\r\n]*)") or ""
    if version ~= DEVICE_PROBE_CACHE_VERSION then return nil, "version_mismatch" end
    if not cachedAt then return nil, "timestamp_missing" end
    if tostring(cachedPython) ~= tostring(PYTHON_PATH or "") then return nil, "python_changed" end
    if tostring(cachedSeparator) ~= tostring(SEPARATOR_SCRIPT or "") then return nil, "separator_changed" end
    local expired = (now or os.time()) - cachedAt > DEVICE_PROBE_CACHE_TTL_SECONDS
    if expired and not allowExpired then return nil, "expired" end
    return content, expired and "expired" or "fresh", cachedAt
end

local function sanitizeFriendlyName(name)
    if not name then return "" end
    local raw = tostring(name):gsub("%c", " ")
    local lbl = raw
    lbl = lbl:gsub("^%s+", "")
    lbl = lbl:gsub("%(%s*[Tt][Mm]%s*%)", "")
    lbl = lbl:gsub("%(%s*[Rr]%s*%)", "")
    lbl = lbl:gsub("[Aa][Mm][Dd]%s*[Rr]adeon%s*", "")
    lbl = lbl:gsub("[Nn][Vv][Ii][Dd][Ii][Aa]%s*[Gg]e[Ff]orce%s*", "")
    lbl = lbl:gsub("[Nn][Vv][Ii][Dd][Ii][Aa]%s*", "")
    lbl = lbl:gsub("[Ii][Nn][Tt][Ee][Ll]%s*", "")
    lbl = lbl:gsub("%(%s*[Ee]xternal%s*%)", "eGPU")
    lbl = lbl:gsub("%(%s*[Ii]nternal%s*%)", "iGPU")
    lbl = lbl:gsub("%s*[Ll]aptop%s*[Gg]PU%s*$", "")
    lbl = lbl:gsub("%s*[Gg]raphics%s*$", "")
    lbl = lbl:gsub("%s*[Gg]PU%s*$", "")
    lbl = lbl:gsub("%s+", " ")
    lbl = lbl:gsub("^%s+", ""):gsub("%s+$", "")
    if lbl == "" or lbl:match("^%(%s*[Tt][Mm]%s*%)$") or #lbl < 3 then
        local fallback = raw
        fallback = fallback:gsub("%(%s*[Tt][Mm]%s*%)", "")
        fallback = fallback:gsub("%(%s*[Rr]%s*%)", "")
        fallback = fallback:gsub("^%s+", ""):gsub("%s+$", "")
        fallback = fallback:gsub("^[Aa][Mm][Dd]%s+", "")
        fallback = fallback:gsub("^[Nn][Vv][Ii][Dd][Ii][Aa]%s+", "")
        fallback = fallback:gsub("%s+", " ")
        lbl = fallback ~= "" and fallback or raw
    end
    return lbl
end

local function isPlaceholderGpuName(name)
    local n = tostring(name or ""):lower()
    if n == "" then return true end
    if n:match("^cuda%s*%d*$") then return true end
    if n:match("^cuda%s*gpu%s*%d*$") then return true end
    if n:match("^directml%s*%d*$") then return true end
    if n:match("^directml%s*gpu%s*%d*$") then return true end
    if n:match("^gpu%s*%d*$") then return true end
    return false
end

local function isAmdGpuName(name)
    local n = string.lower(tostring(name or ""))
    if n == "" then return false end
    return n:find("amd", 1, true) or n:find("radeon", 1, true) or n:find("gfx", 1, true)
end

-- The single shared display-name formatter for hardware labels (Stage K-R3.01).
-- Presentation only: canonical device identifiers, the fullName/marketing_name
-- values used by tooltips, logs and Support Bundles, and every detection,
-- qualification and scheduling decision stay untouched here. Labels in the
-- device picker, Progress window, Complete window and Component Setup all go
-- through this one function, so a name reads the same everywhere.
--
-- Recognized vendor families keep the model name and lose marketing noise:
--   "CPU · AMD Ryzen 7 7840HS w/ Radeon 780M Graphics" -> "CPU · AMD Ryzen 7 7840HS"
--   "Intel(R) Core(TM) Ultra 7 255H with Intel Graphics" -> "Intel Core Ultra 7 255H"
--   "NVIDIA GeForce RTX 4070 Laptop GPU" -> unchanged (model already readable)
--   "Apple M3 Pro" -> unchanged
-- A processor head only loses a trailing integrated-graphics clause. A name
-- from an unrecognized family is returned exactly as it was passed in, so an
-- unusual or future hardware name is never rewritten.
function DEVICE_RUNTIME.formatHardwareDisplayName(name)
    if not name then return "" end
    local raw = tostring(name)
    if raw == "" then return raw end

    -- A display label can carry the runtime kind or backend before the hardware
    -- part ("CPU · ...", "AMD ROCm · ..."). Only the hardware part is formatted.
    local separatorAt = raw:find(" · ", 1, true)
    local prefix = separatorAt and raw:sub(1, separatorAt - 1) or ""
    local hardware = separatorAt and raw:sub(separatorAt + 3) or raw
    if hardware == "" then return raw end

    local cleaned = hardware:gsub("%c", " ")
    cleaned = cleaned:gsub("%(%s*[Tt][Mm]%s*%)", "")
    cleaned = cleaned:gsub("%(%s*[Rr]%s*%)", "")
    cleaned = cleaned:gsub("%s+", " ")
    cleaned = cleaned:gsub("^%s+", ""):gsub("%s+$", "")
    local lower = cleaned:lower()

    local isProcessorHead = lower:find("ryzen", 1, true) or lower:find("athlon", 1, true)
        or lower:match("^intel%s+core") or lower:match("^intel%s+ultra")
        or lower:match("^apple%s+m%d") or lower:match("^m%d")
        or lower:match("^nvidia%s+grace") or lower:match("^nvidia%s+tegra")
    local isKnownVendorName = isProcessorHead
        or lower:find("amd", 1, true) or lower:find("intel", 1, true)
        or lower:find("nvidia", 1, true) or lower:find("apple", 1, true)
        or lower:find("radeon", 1, true) or lower:find("geforce", 1, true)
        or lower:match("%f[%a]rtx%s*%d") or lower:match("%f[%a]gtx%s*%d")
    if not isKnownVendorName then return raw end

    if isProcessorHead then
        local head, clause = cleaned:match("^(.-)%s+[Ww]%s*/%s*(.-)$")
        if not head then
            head, clause = cleaned:match("^(.-)%s+[Ww]ith%s+(.-)$")
        end
        if head and head ~= "" then
            local clauseLower = tostring(clause or ""):lower()
            if clauseLower:find("graphics", 1, true) or clauseLower:find("radeon", 1, true) then
                cleaned = head
            end
        end
    end

    if prefix == "" then return cleaned end
    return prefix .. " · " .. cleaned
end

local function rocmShortName(base)
    if not base or base == "" then return base end
    local b = tostring(base)
    local rx = b:match("RX%s*%d+")
    if rx then return rx end
    local rad = b:match("Radeon%s+RX%s*%d+") or b:match("Radeon%s+[%w%-]+")
    if rad then return rad end
    local amd = b:match("AMD%s+Radeon%s+[%w%-]+")
    if amd then
        return amd:gsub("^AMD%s+", "")
    end
    return b
end

local function nvidiaShortName(base)
    if not base or base == "" then return base end
    local b = tostring(base)
    local rtx = b:match("RTX%s*%d+")
    if rtx then return rtx end
    local gtx = b:match("GTX%s*%d+")
    if gtx then return gtx end
    local quadro = b:match("Quadro%s+[%w%-]+")
    if quadro then return quadro end
    return b
end

local function isGpuLikeDevice(dev)
    if not dev or not dev.id then return false end
    local id = tostring(dev.id or "")
    return dev.type == "cuda" or dev.type == "directml" or id:match("^cuda:%d+$") or id:match("^directml:%d+$")
end

local function deviceBackendPrefix(dev)
    if not dev or not dev.id then return nil end
    local id = tostring(dev.id or "")
    if dev.type == "directml" or id:match("^directml") then return "DML" end
    if dev.type == "cuda" or id:match("^cuda") then
        if OS == "Linux" then
            local nm = dev.fullName or dev.name or ""
            if isAmdGpuName(nm) then
                return "ROCm"
            end
        end
        return "CUDA"
    end
    return nil
end

local function buildRuntimeGpuUiLabel(dev, gpuCount)
    if not dev then return "" end
    local backend = deviceBackendPrefix(dev)
    local base = DEVICE_RUNTIME.formatHardwareDisplayName(sanitizeFriendlyName(dev.fullName or dev.name or dev.id)) or ""
    if base == "" or isPlaceholderGpuName(base) then
        base = DEVICE_RUNTIME.formatHardwareDisplayName(sanitizeFriendlyName(dev.name or dev.id)) or ""
    end
    local idx = tonumber(tostring(dev.id or ""):match(":(%d+)$")) or 0
    local suffix = gpuCount > 1 and (" " .. tostring(idx)) or ""

    if OS == "Windows" then
        if backend == "CUDA" then
            local short = nvidiaShortName(base)
            if base ~= "" and not isPlaceholderGpuName(base) then
                return short .. suffix
            end
            return "NVIDIA CUDA" .. suffix
        end
        if backend == "DML" then
            if base ~= "" and not isPlaceholderGpuName(base) then
                return base
            end
            return "DirectML" .. suffix
        end
    end

    if backend == "ROCm" then
        local short = rocmShortName(base)
        if short and short ~= "" then
            return short
        end
    end

    if base == "" or isPlaceholderGpuName(base) then
        base = "GPU" .. tostring(idx)
    end
    return base
end

local function runtimeDeviceListSignature(devices)
    local parts = {}
    for _, dev in ipairs(devices or {}) do
        parts[#parts + 1] = table.concat({
            tostring(dev and dev.id or ""),
            tostring(dev and dev.uiName or dev and dev.name or ""),
            tostring(dev and dev.fullName or dev and dev.name or ""),
            tostring(dev and dev.type or ""),
            tostring(dev and dev.descKey or ""),
        }, "|")
    end
    return table.concat(parts, "\n")
end

local function markDeviceUiSource(source)
    RUNTIME_DEVICE_UI_SEED_SOURCE = source
    debugLog("device_ui_seed_source=" .. tostring(source or ""))
end

local function markDeviceUiRefreshReason(reason)
    RUNTIME_DEVICE_UI_REFRESH_REASON = reason
    debugLog("device_ui_refresh_reason=" .. tostring(reason or ""))
end

local function parseDeviceListFromPythonOutput(out)
    if not out or out == "" then return nil, nil end
    local devices = {}
    devices.plus = {}
    local envJson = nil
    local skipNote = nil
    local sawMachine = false
    local sawAlt = false
    local skips = {}

    for line in out:gmatch("[^\r\n]+") do
        if line:match("^STEMWERK_DEVICE\t") then
            sawMachine = true
            local id, name, typ = line:match("^STEMWERK_DEVICE\t([^\t]*)\t([^\t]*)\t([^\t]*)$")
            if id and id ~= "" then
                devices[#devices + 1] = { id = id, name = name ~= "" and name or id, type = typ or "", desc = "" }
            end
        elseif line:match("^STEMWERK_DEVICE_IDENTITY\t") then
            local id, identity = line:match("^STEMWERK_DEVICE_IDENTITY\t([%w:]+)\t([%w%.]+)$")
            for _, dev in ipairs(devices) do
                if id and dev.id == id then dev.identity = identity end
            end
        elseif line:match("^STEMWERK_PLUS_DEVICE\t") then
            local mode, id, backend, identity, name = line:match(
                "^STEMWERK_PLUS_DEVICE\t([%w_]+)\t([%w_:]+)\t([%w_]+)\t([%w]+)\t([^\t]+)$")
            if mode and id and identity then
                devices.plus[mode] = devices.plus[mode] or {}
                table.insert(devices.plus[mode], { id = id, name = name, type = backend, identity = identity })
            end
        elseif line:match("^STEMWERK_DEVICE_SKIPPED\t") then
            local id, name, reason = line:match("^STEMWERK_DEVICE_SKIPPED\t([^\t]*)\t([^\t]*)\t(.*)$")
            if id and id ~= "" then
                skips[#skips + 1] = { id = id, name = name or id, reason = reason or "" }
            end
        elseif line:match("^STEMWERK_CUDA_DEVICE\t") then
            sawAlt = true
            local id, name = line:match("^STEMWERK_CUDA_DEVICE\t([^\t]*)\t(.*)$")
            if id and id ~= "" then
                devices[#devices + 1] = { id = id, name = (name and name ~= "" and name) or id, type = "cuda", desc = "" }
            end
        elseif line:match("^STEMWERK_DML_DEVICE\t") then
            sawAlt = true
            local id, name = line:match("^STEMWERK_DML_DEVICE\t([^\t]*)\t(.*)$")
            if id and id ~= "" then
                devices[#devices + 1] = { id = id, name = (name and name ~= "" and name) or id, type = "directml", desc = "" }
            end
        elseif line:match("^STEMWERK_DML_ALIAS\t") then
            sawAlt = true
            local id, name = line:match("^STEMWERK_DML_ALIAS\t([^\t]*)\t(.*)$")
            if id and id ~= "" then
                devices[#devices + 1] = { id = id, name = (name and name ~= "" and name) or id, type = "directml", desc = "" }
            end
        elseif line:match("^STEMWERK_MPS_DEVICE\t") then
            sawAlt = true
            local id, name = line:match("^STEMWERK_MPS_DEVICE\t([^\t]*)\t(.*)$")
            if id and id ~= "" then
                devices[#devices + 1] = { id = id, name = (name and name ~= "" and name) or id, type = "mps", desc = "" }
            end
        elseif line:match("^STEMWERK_ENV_JSON%s+") then
            envJson = line:gsub("^STEMWERK_ENV_JSON%s+", "")
        end
    end

    if not sawMachine and not sawAlt then
        for line in out:gmatch("[^\r\n]+") do
            local id, name, typ = line:match("^%s*([%w%-%_:%./]+):%s*(.-)%s*%(([%w%-%_]+)%)%s*$")
            if id and name and typ then
                devices[#devices + 1] = { id = id, name = name ~= "" and name or id, type = typ or "", desc = "" }
            end
        end
    end

    if #skips > 0 then
        local parts = {}
        for _, s in ipairs(skips) do
            local label = (s.id or "") .. (s.name and s.name ~= "" and (" — " .. s.name) or "")
            local reason = s.reason or ""
            parts[#parts + 1] = label .. (reason ~= "" and ("\n" .. reason) or "")
        end
        skipNote = "Not available:\n" .. table.concat(parts, "\n\n")
    end

    if #devices == 0 then return nil, envJson, skipNote end
    return devices, envJson, skipNote
end

local function buildDeviceNoteFromEnvJson(envJson, devices)
    local noteKey = nil
    local onlyCpu = true
    if devices then
        for _, d in ipairs(devices) do
            if d.id ~= "cpu" and d.id ~= "auto" then
                onlyCpu = false
                break
            end
        end
    end

    if onlyCpu and OS == "Linux" then
        noteKey = "device_note_linux_no_gpu"
    end

    if envJson and envJson ~= "" then
        if OS == "Linux"
            and envJson:find('"rocm_path_exists"%s*:%s*true')
            and envJson:find('"torch"%s*:%s*".-%+cu')
            and envJson:find('"cuda_available"%s*:%s*false')
            and (envJson:find('"torch_hip"%s*:%s*null') or envJson:find('"torch_hip"%s*:%s*""')) then
            noteKey = "device_note_linux_cuda_build"
        end

        if envJson:find('"cuda_available"%s*:%s*false') and OS ~= "Windows" and OS ~= "macOS" then
            noteKey = noteKey or "device_note_cuda_unavailable"
        end
        if envJson:find('"mps_available"%s*:%s*false') and OS == "macOS" then
            noteKey = noteKey or "device_note_mps_unavailable"
        end
    end

    return noteKey
end

local function formatBackendReasonForUi(reason, deviceName)
    local text = tostring(reason or "")
    if text == "" then return "" end

    local normalizedDevice = tostring(deviceName or ""):gsub("^%s+", ""):gsub("%s+$", ""):lower()
    local parts = {}
    local seen = {}

    for raw in text:gmatch("[^;]+") do
        local part = tostring(raw or ""):gsub("^%s+", ""):gsub("%s+$", "")
        local lower = part:lower()

        if lower == "device_probe_failed" then
            part = ""
        elseif lower == "backend_install_failed" then
            part = "Backend install failed; using CPU"
        elseif lower == "backend_force_cpu" then
            part = "CPU fallback forced"
        elseif lower == "bootstrap_cuda_confirmed" then
            part = "CUDA runtime confirmed"
        elseif lower == "bootstrap_directml_confirmed" then
            part = "DirectML runtime confirmed"
        elseif lower == "device_name_probe_failed" then
            part = "GPU model name could not be confirmed; the listed device may still work."
        end

        local normalizedPart = part:lower()
        if normalizedPart ~= "" and normalizedPart ~= normalizedDevice and not seen[normalizedPart] then
            seen[normalizedPart] = true
            parts[#parts + 1] = part
        end
    end

    return table.concat(parts, "; ")
end

function DEVICE_RUNTIME.backendTypeLabel(dev)
    if not dev or not dev.id then return "" end
    local id = tostring(dev.id)
    if id == "auto" then return "Auto" end
    if id == "cpu" then return "CPU" end
    if dev.type == "directml" or id:match("^directml") then return "DirectML" end
    if dev.type == "cuda" or id:match("^cuda") then
        if OS == "Linux" then
            local gpuName = string.lower(tostring(dev.fullName or dev.name or ""))
            if gpuName:find("amd", 1, true) or gpuName:find("radeon", 1, true) or gpuName:find("gfx", 1, true) then
                return "ROCm"
            end
        end
        return "CUDA"
    end
    if dev.type == "mps" or id == "mps" then return "Apple MPS" end
    return id
end

local function envJsonBool(envJson, key)
    if not envJson or envJson == "" or not key then return nil end
    if envJson:find('"' .. key .. '"%s*:%s*true') then return true end
    if envJson:find('"' .. key .. '"%s*:%s*false') then return false end
    return nil
end

local function isAppleSiliconMpsPlatform()
    return OS == "macOS" and (ARCH == "arm64" or ARCH == "aarch64")
end

local function hasMpsDevice(devices)
    for _, d in ipairs(devices or {}) do
        if tostring(d.id or "") == "mps" or tostring(d.type or "") == "mps" then
            return true
        end
    end
    return false
end

local function filterExplicitMpsDevices(devices, envJson)
    local mpsAvailable = envJsonBool(envJson, "mps_available")
    local allowMps = isAppleSiliconMpsPlatform() and mpsAvailable == true
    local filtered = {}
    for _, d in ipairs(devices or {}) do
        local isMps = tostring(d.id or "") == "mps" or tostring(d.type or "") == "mps"
        if not isMps or allowMps then
            filtered[#filtered + 1] = d
        end
    end
    return filtered
end

-- The device the user chose, kept apart from SETTINGS.device: reading a list of devices replaces a
-- setting that is not in it, and a number alone does not say which card it was. With two cards
-- "directml:0" becomes "directml" when one is gone, and that is the other card.
local function isCard(id)
    id = tostring(id or ""):lower()
    return id ~= "" and id ~= "auto" and id ~= "cpu"
end

-- "rtx 3060", "9070 xt" or "780m"; empty for a name that does not tell which card it is.
local function cardModel(name)
    name = tostring(name or ""):lower()
    if name:match("^directml") then return "" end
    local number, suffix = name:match("(%d%d%d+m?)%s*(%a*)")
    if not number then return "" end
    return (suffix == "xt" or suffix == "xtx" or suffix == "ti" or suffix == "super") and (number .. " " .. suffix) or number
end

local function chosenDevice()
    local stored = reaper and reaper.GetExtState and reaper.GetExtState("STEMwerk", "chosen_device") or ""
    local id, name, identity = tostring(stored):match("^([^|]+)|([^|]*)|?([^|]*)$")
    return id, name or "", identity or ""
end

-- Two descriptions of one card, as far as can be told: by identity when both have one, else by model.
local function sameCard(name, identity, dev)
    if identity ~= "" and dev.identity then return identity == dev.identity end
    local model, other = cardModel(name), cardModel(dev.fullName or dev.name)
    return model == "" or other == "" or model == other
end

-- "cuda" and "cuda:0" are two names for the first card.
local function sameNumber(a, b)
    a, b = tostring(a or ""):lower(), tostring(b or ""):lower()
    return a == b or a:gsub(":0$", "") == b:gsub(":0$", "")
end

function DEVICE_RUNTIME.rememberChosenDevice(id, name, identity)
    if not identity then
        -- Direct Kit has a list of its own, without identities.
        for _, dev in ipairs(RUNTIME_DEVICES or {}) do
            if isCard(id) and dev.identity and sameNumber(dev.id, id) and sameCard(name, "", dev) then identity = dev.identity end
        end
    end
    if reaper and reaper.SetExtState then
        local clean = tostring(name or ""):gsub("[|\r\n]", " ")
        reaper.SetExtState("STEMwerk", "chosen_device", table.concat({ tostring(id), clean, identity or "" }, "|"), true)
    end
end

function DEVICE_RUNTIME.chosenDeviceName()
    local id, name = chosenDevice()
    return name ~= "" and name or id or ""
end

-- The worker refused the chosen device, so the list on disk is out of date.
function DEVICE_RUNTIME.forgetDeviceList()
    local path = deviceProbeCachePath()
    if path then os.remove(path) end
end

-- A choice of an earlier version has no record yet.
local function rememberEarlierChoice()
    if not chosenDevice() and SETTINGS and isCard(SETTINGS.device) then
        DEVICE_RUNTIME.rememberChosenDevice(SETTINGS.device, "")
    end
end

-- The chosen card in a list, also under another number; nil when it is not there or when more than
-- one card could be the one.
function DEVICE_RUNTIME.findChosenDevice(list)
    local id, name, identity = chosenDevice()
    if not id or not isCard(id) then return nil end
    local others = {}
    for _, dev in ipairs(list or {}) do
        local kind = tostring(dev.id or ""):lower():match("^(%a+)")
        if kind == id:lower():match("^(%a+)") and sameCard(name, identity, dev) then
            if sameNumber(dev.id, id) then return dev end
            if (identity ~= "" and dev.identity) or cardModel(name) ~= "" and cardModel(dev.fullName or dev.name) ~= "" then
                others[#others + 1] = dev
            end
        end
    end
    return #others == 1 and others[1] or nil
end

-- After reading a list: back to the chosen card when it is there, never to another one.
function DEVICE_RUNTIME.followChosenDevice(list)
    if not (SETTINGS and isCard((chosenDevice()))) then return end
    local dev = DEVICE_RUNTIME.findChosenDevice(list)
    if dev then
        local _, name, identity = chosenDevice()
        if cardModel(dev.fullName or dev.name) ~= "" then name = dev.fullName or dev.name end
        DEVICE_RUNTIME.rememberChosenDevice(dev.id, name, dev.identity or identity)
    end
    local device = dev and dev.id or (isCard(SETTINGS.device) and "auto" or SETTINGS.device)
    if SETTINGS.device ~= device then
        SETTINGS.device = device
        if saveSettings then saveSettings() end
    end
end

-- Before a run: the name of a chosen card that is not there, or nil. The list may be ten minutes
-- old here; the worker checks the card again. Direct Kit has its own runtime, which can use a card
-- that this list does not know; then the worker asks that runtime.
function DEVICE_RUNTIME.missingChosenDevice(direct)
    rememberEarlierChoice()
    local id, _, identity = chosenDevice()
    if not isCard(id) then return nil end
    local kept = SETTINGS.device
    if not direct or OS == "macOS" or identity == "" or not isCard(kept) then
        DEVICE_RUNTIME.refreshRuntimeDevicesForRun(id)
    end
    local dev = DEVICE_RUNTIME.findChosenDevice(RUNTIME_DEVICES)
    if dev then
        if not sameNumber(SETTINGS.device, dev.id) then
            SETTINGS.device = dev.id
            if saveSettings then saveSettings() end
        end
        return nil
    end
    if direct and isCard(kept) and OS ~= "macOS" then
        local others = false
        for _, dev in ipairs(RUNTIME_DEVICES or {}) do
            others = others or tostring(dev.id or ""):match("^%a+") == id:match("^%a+")
        end
        if not RUNTIME_DEVICES or (identity == "" and not others) then
            SETTINGS.device = kept
            return nil
        end
    end
    return DEVICE_RUNTIME.chosenDeviceName()
end

function DEVICE_RUNTIME.applyRuntimeDevicesFromParsed(devices, envJson, now, opts)
    rememberEarlierChoice()
    now = now or os.time()
    opts = opts or {}
    local skipQuickBench = (OS == "Windows") and (opts.skipQuickBench == true)
    RUNTIME_PLUS_DEVICES = devices and devices.plus or nil

    if not devices then
        debugLog("  probe FAILED -> safe device list (Auto/CPU)")
        RUNTIME_DEVICE_SKIP_NOTE = nil
        RUNTIME_DIRECTML_POSSIBLE = nil
        RUNTIME_CUDA_COUNT = nil
        RUNTIME_DEVICES = DEVICE_RUNTIME.runtimeDeviceSafeList()
        RUNTIME_DEVICE_NOTE_KEY = "device_note_probe_failed"
        RUNTIME_DEVICE_PROBE_DEBUG = "probe_failed"
        RUNTIME_DEVICE_LAST_PROBE = now
        if SETTINGS and SETTINGS.device and SETTINGS.device ~= "auto" and SETTINGS.device ~= "cpu" then
            SETTINGS.device = "auto"
            if saveSettings then saveSettings() end
        end
        return
    end

    local function hasId(list, id)
        for _, d in ipairs(list) do
            if d.id == id then return true end
        end
        return false
    end
    if not hasId(devices, "auto") then
        table.insert(devices, 1, { id = "auto", name = "Auto", type = "auto", desc = "" })
    end
    if not hasId(devices, "cpu") then
        table.insert(devices, 2, { id = "cpu", name = "CPU", type = "cpu", desc = "" })
    end

    RUNTIME_DEVICE_PROBE_DEBUG = "ok"

    local gpuOptionCount = 0
    for _, dev in ipairs(devices) do
        if isGpuLikeDevice(dev) then
            gpuOptionCount = gpuOptionCount + 1
        end
    end

    local function loadDeviceMap()
        local map = {}

        local function readMapFile(mapPath)
            local f = io.open(mapPath, "r")
            if not f then return end
            local ok, data = pcall(function() return f:read("*a") end)
            f:close()
            if not (ok and data and data ~= "") then return end
            for k, v in data:gmatch('"([^"]+)"%s*:%s*"([^"]+)"') do
                map[k] = v
            end
        end

        local host = os.getenv("COMPUTERNAME") or os.getenv("HOSTNAME") or ""
        host = tostring(host):gsub("%s+", "")
        local home = C.getHome()
        local candidates = {}

        if home and host ~= "" then
            if C.PATH_SEP == "\\" then
                table.insert(candidates, home .. "\\.STEMwerk\\device_map_" .. host .. ".json")
                table.insert(candidates, home .. "\\Documents\\STEMwerk\\device_map_" .. host .. ".json")
            else
                table.insert(candidates, home .. "/.STEMwerk/device_map_" .. host .. ".json")
                table.insert(candidates, home .. "/Documents/STEMwerk/device_map_" .. host .. ".json")
            end
        end

        for _, mapPath in ipairs(candidates) do
            readMapFile(mapPath)
        end

        if next(map) then return map end
        return nil
    end

    local deviceMap = loadDeviceMap() or {}
    local function mappedDeviceName(id)
        if not id or not deviceMap then return nil end
        if deviceMap[id] then return deviceMap[id] end
        local idx = tostring(id):match("^directml:(%d+)$")
        if idx then
            return deviceMap["privateuseone:" .. idx]
        end
        return nil
    end

    if OS ~= "Windows" then
        local filtered = {}
        for _, d in ipairs(devices) do
            if d.type ~= "directml" and not (d.id and d.id:match("^directml")) then
                filtered[#filtered + 1] = d
            end
        end
        devices = filtered
    end

    devices = filterExplicitMpsDevices(devices, envJson)


    local directmlPossible = envJsonBool(envJson, "directml_possible")
    if OS ~= "Windows" then
        directmlPossible = false
    end
    if directmlPossible == nil then
        for _, d in ipairs(devices) do
            if d.type == "directml" or (d.id and d.id:match("^directml")) then
                directmlPossible = true
                break
            end
        end
    end
    RUNTIME_DIRECTML_POSSIBLE = directmlPossible
    if envJson and envJson ~= "" then
        RUNTIME_CUDA_COUNT = tonumber(envJson:match('"cuda_count"%s*:%s*(%d+)')) or RUNTIME_CUDA_COUNT
    else
        RUNTIME_CUDA_COUNT = nil
    end

    for _, d in ipairs(devices) do
        d.fullName = d.name
        local mapped = mappedDeviceName(d.id)
        if mapped then
            d.fullName = mapped
        end
        if isGpuLikeDevice(d) then
            d.uiName = buildRuntimeGpuUiLabel(d, gpuOptionCount)
        else
            d.uiName = DEVICE_RUNTIME.formatHardwareDisplayName(d.name)
        end
        if d.id == "auto" then
            d.descKey = "device_auto_desc"
        elseif d.id == "cpu" then
            d.descKey = "device_cpu_desc"
        elseif d.type == "cuda" then
            d.descKey = "device_cuda_desc"
        elseif d.type == "directml" then
            d.descKey = "device_directml_desc"
        elseif d.type == "mps" then
            d.descKey = "device_mps_desc"
            d.uiName = type(C.T) == "function" and (C.T("device_mps_label") or d.uiName) or d.uiName
        end
    end

    local previousSignature = runtimeDeviceListSignature(RUNTIME_DEVICES)
    local nextSignature = runtimeDeviceListSignature(devices)
    if previousSignature == nextSignature then
        markDeviceUiRefreshReason("unchanged")
    else
        markDeviceUiRefreshReason("changed")
    end

    RUNTIME_DEVICES = devices
    RUNTIME_DEVICE_NOTE_KEY = buildDeviceNoteFromEnvJson(envJson, devices)
    RUNTIME_DEVICE_LAST_PROBE = now

    if SETTINGS.device == "mps" and not hasMpsDevice(RUNTIME_DEVICES) then
        SETTINGS.device = "cpu"
        saveSettings()
    end

    local function parseBenchOutput(out)
        if not out then return nil end
        for line in out:gmatch("[^\r\n]+") do
            local s = line:match("elapsed=([%d%.]+)s") or line:match("Completed on device=.*elapsed=([%d%.]+)s")
            if s then
                local n = tonumber(s)
                if n then return n end
            end
        end
        return nil
    end

    local function quickBenchDevice(d)
        if not d or not d.id then return nil end
        if not (d.type == "directml" or d.type == "cuda" or (d.id and d.id:match("^directml:%d+$") or d.id:match("^cuda:%d+$"))) then
            return nil
        end
        local benchScript = C.script_path .. "check_directml_runtime.py"
        if not C.fileExists(benchScript) then
            benchScript = (C.repo_root or "") .. "scripts" .. C.PATH_SEP .. "reaper" .. C.PATH_SEP .. "check_directml_runtime.py"
            if not C.fileExists(benchScript) then return nil end
        end
        local idx = tonumber((d.id or ""):match("%d+$")) or 0
        if not (C.quoteArg(PYTHON_PATH) and C.quoteArg(benchScript)) then return nil end
        local cmd = C.quoteArg(PYTHON_PATH) .. " -u " .. C.quoteArg(benchScript) .. " --size 800 --iters 1 --dml-device " .. tostring(idx)
        local rc, out = execCapture(cmd, 20000)
        if rc ~= 0 then return nil end
        return parseBenchOutput(out)
    end

    local function autoSelectBestDevice(list)
        if not list or #list == 0 then return end
        local bestId = nil
        local bestTime = nil
        local tried = 0
        for _, d in ipairs(list) do
            if tried >= 3 then break end
            local t = quickBenchDevice(d)
            if t then
                tried = tried + 1
                if not bestTime or t < bestTime then
                    bestTime = t
                    bestId = d.id
                end
            end
        end
        if bestId and SETTINGS and (not SETTINGS.device or SETTINGS.device == "auto") then
            SETTINGS.device = bestId
            if saveSettings then saveSettings() end
            RUNTIME_DEVICE_NOTE_KEY = "device_note_auto_selected"
            debugLog("Auto-selected best device: " .. tostring(bestId) .. " time=" .. tostring(bestTime))
        end
    end

    if not skipQuickBench then
        pcall(function() autoSelectBestDevice(RUNTIME_DEVICES) end)
    end

    if SETTINGS and SETTINGS.device then
        local ok = false
        for _, d in ipairs(RUNTIME_DEVICES) do
            if d.id == SETTINGS.device then ok = true break end
        end
        if not ok then
            SETTINGS.device = "auto"
            if saveSettings then saveSettings() end
        end
    end
    DEVICE_RUNTIME.followChosenDevice(RUNTIME_DEVICES)
    return true
end

function DEVICE_RUNTIME.startRuntimeDeviceProbeAsync(force)
    force = force or false
    local now = os.time()
    if not force and RUNTIME_DEVICES and (now - (RUNTIME_DEVICE_LAST_PROBE or 0) < 10) then
        return false
    end
    if RUNTIME_DEVICE_PROBE and RUNTIME_DEVICE_PROBE.active then
        return false
    end

    if not force and DEVICE_RUNTIME.applyCachedRuntimeDevices() then
        debugLog("=== Device probe: loaded from capabilities ===")
        return false
    end

    local function getTempDirEarly()
        if OS == "Windows" then
            return os.getenv("TEMP") or os.getenv("TMP") or "C:\\Temp"
        end
        local flatpakTemp = C.getFlatpakTempBase()
        if flatpakTemp then return flatpakTemp end
        return os.getenv("TMPDIR") or "/tmp"
    end
    local function makeDirEarly(path)
        if type(path) ~= "string" or path == "" or path:find("%z") or path:find("[\r\n]") then return false end
        if directoryExists(path) then return true end
        if reaper and reaper.RecursiveCreateDirectory then
            local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
            return ok and type(result) == "number" and result > 0 and directoryExists(path)
        end
        if OS == "Windows" then return false end
        os.execute('mkdir -p "' .. path .. '" 2>/dev/null')
        return directoryExists(path)
    end
    local function uniqueProbeDir()
        local t = (reaper and reaper.time_precise) and reaper.time_precise() or os.clock() or 0
        local ms = math.floor(t * 1000)
        return getTempDirEarly() .. C.PATH_SEP .. "STEMwerk_devprobe_" .. tostring(os.time()) .. "_" .. tostring(ms)
    end

    local probeDir = uniqueProbeDir()
    if not makeDirEarly(probeDir) then
        RUNTIME_DEVICE_PROBE_DEBUG = "directory_creation_failed"
        return false
    end

    local outFile = probeDir .. C.PATH_SEP .. "probe_out.txt"
    local doneFile = probeDir .. C.PATH_SEP .. "done.txt"
    local pidFile = probeDir .. C.PATH_SEP .. "pid.txt"
    local rcFile = probeDir .. C.PATH_SEP .. "rc.txt"

    RUNTIME_DEVICE_PROBE = {
        active = true,
        startedAt = os.clock(),
        dir = probeDir,
        outFile = outFile,
        doneFile = doneFile,
        pidFile = pidFile,
        rcFile = rcFile,
    }
    RUNTIME_DEVICE_PROBE_DEBUG = "async_running"

    debugLog("=== Device probe: async start ===")
    debugLog("  dir=" .. tostring(probeDir))

    if not RUNTIME_DEVICES then
        RUNTIME_DEVICES = DEVICE_RUNTIME.runtimeDeviceSafeList()
        markDeviceUiSource("fallback")
    end
    RUNTIME_DEVICE_NOTE_KEY = "device_note_probing"

    if OS == "Windows" then
        local vbsPath = probeDir .. C.PATH_SEP .. "run_probe_hidden.vbs"
        local vbsFile = io.open(vbsPath, "w")
        if not vbsFile then
            debugLog("Async probe: failed to write VBS")
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end

        local psPath = probeDir .. C.PATH_SEP .. "run_probe_hidden.ps1"
        local psScript = io.open(psPath, "w")
        if not psScript then
            vbsFile:close()
            debugLog("Async probe: failed to write PowerShell launcher")
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end

        local errFile = probeDir .. C.PATH_SEP .. "probe_error.txt"
        for _, value in ipairs({ PYTHON_PATH, SEPARATOR_SCRIPT, outFile, rcFile, doneFile, psPath, vbsPath, errFile }) do
            if type(value) ~= "string" or value:find("%z") or value:find("[\r\n]") then
                psScript:close()
                vbsFile:close()
                RUNTIME_DEVICE_PROBE.active = false
                return false
            end
        end
        local quotedSeparator = C.quoteArg(SEPARATOR_SCRIPT)
        if not quotedSeparator then
            psScript:close()
            vbsFile:close()
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end
        systemHelper = systemHelper or dofile(scriptDir .. "STEMwerk_System.lua")
        local lit = systemHelper.windowsPsLiteral
        psScript:write("$ErrorActionPreference='Stop'\n")
        psScript:write("$py=" .. lit(PYTHON_PATH) .. "\n")
        psScript:write("$out=" .. lit(outFile) .. "\n")
        psScript:write("$err=" .. lit(errFile) .. "\n")
        psScript:write("$rc=" .. lit(rcFile) .. "\n")
        psScript:write("$done=" .. lit(doneFile) .. "\n")
        psScript:write("$outLast=" .. lit(C.script_path .. "probe_out_last.txt") .. "\n")
        psScript:write("$rcLast=" .. lit(C.script_path .. "probe_rc_last.txt") .. "\n")
        psScript:write("$args1=@('-u'," .. lit(quotedSeparator) .. ",'--list-devices-machine')\n")
        psScript:write("$args2=@('-u'," .. lit(quotedSeparator) .. ",'--list-devices')\n")
        psScript:write("function Invoke-Probe([string[]]$Arguments) {\n")
        psScript:write("  Remove-Item -LiteralPath $out,$err -Force -ErrorAction SilentlyContinue\n")
        local bracketed = (outFile .. errFile):find("[%[%]]") ~= nil -- Start-Process cannot redirect there.
        local startLines = { "  $p=Start-Process -FilePath $py -ArgumentList $Arguments -WindowStyle Hidden -PassThru -RedirectStandardOutput $out -RedirectStandardError $err" }
        if bracketed then startLines = systemHelper.windowsRedirectedStart("$py", "$Arguments", "$out", "$err") end
        psScript:write(table.concat(startLines, "\n") .. "\n")
        psScript:write("  $p.WaitForExit()\n")
        if bracketed then psScript:write(systemHelper.windowsRedirectedEnd .. "\n") end
        psScript:write("  if (Test-Path -LiteralPath $err) { Get-Content -LiteralPath $err | Add-Content -LiteralPath $out }\n")
        psScript:write("  return [int]$p.ExitCode\n")
        psScript:write("}\n")
        psScript:write("$exitCode=1\n")
        psScript:write("try {\n")
        psScript:write("  $exitCode=Invoke-Probe $args1\n")
        psScript:write("  if ($exitCode -ne 0) { $exitCode=Invoke-Probe $args2 }\n")
        psScript:write("} catch {\n")
        psScript:write("  ($_ | Out-String) | Out-File -LiteralPath $out -Encoding utf8\n")
        psScript:write("  $exitCode=1\n")
        psScript:write("}\n")
        psScript:write("if (-not (Test-Path -LiteralPath $out)) { '' | Out-File -LiteralPath $out -Encoding utf8 }\n")
        psScript:write("Set-Content -LiteralPath $rc -Value $exitCode -Encoding ascii\n")
        psScript:write("Set-Content -LiteralPath $done -Value 'DONE' -Encoding ascii\n")
        psScript:write("Copy-Item -LiteralPath $out -Destination $outLast -Force -ErrorAction SilentlyContinue\n")
        psScript:write("Copy-Item -LiteralPath $rc -Destination $rcLast -Force -ErrorAction SilentlyContinue\n")
        if not psScript:close() then
            vbsFile:close()
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end

        local quotedPsPath = C.quoteArg(psPath)
        local quotedVbsPath = C.quoteArg(vbsPath)
        local quotedPowerShell = C.quoteArg("powershell.exe")
        local quotedWscript = C.quoteArg("wscript.exe")
        if not (quotedPsPath and quotedVbsPath and quotedPowerShell and quotedWscript) then
            vbsFile:close()
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end
        local psCmd = quotedPowerShell .. " -NoProfile -ExecutionPolicy Bypass -File " .. quotedPsPath
        vbsFile:write('Set sh = CreateObject("WScript.Shell")\n')
        vbsFile:write("cmd = " .. systemHelper.windowsVbsLiteral(psCmd) .. "\n")
        vbsFile:write('sh.Run cmd, 0, False\n')
        if not vbsFile:close() then
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end

        local dbgPath = C.script_path .. "probe_debug_last.txt"
        local dbgF = io.open(dbgPath, "w")
        if dbgF then
            dbgF:write("--- PowerShell launcher (for device probe) ---\n" .. psCmd .. "\n")
            dbgF:close()
        end

        local wscriptCmd = quotedWscript .. " " .. quotedVbsPath
        if reaper.ExecProcess then
            reaper.ExecProcess(wscriptCmd, -1)
        else
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end
    else
        local launcherPath = probeDir .. C.PATH_SEP .. "run_bg.sh"
        local script = io.open(launcherPath, "w")
        if not script then
            debugLog("Async probe: failed to write launcher")
            RUNTIME_DEVICE_PROBE.active = false
            return false
        end

        script:write("#!/bin/sh\n")
        script:write("PY=" .. C.quoteArg(PYTHON_PATH) .. "\n")
        script:write("SEP=" .. C.quoteArg(SEPARATOR_SCRIPT) .. "\n")
        script:write("OUT=" .. C.quoteArg(outFile) .. "\n")
        script:write("DONE=" .. C.quoteArg(doneFile) .. "\n")
        script:write("PIDFILE=" .. C.quoteArg(pidFile) .. "\n")
        script:write("RCFILE=" .. C.quoteArg(rcFile) .. "\n")
        script:write("PY_SITE=$(\"$PY\" -c \"import sysconfig; print(sysconfig.get_paths().get('purelib',''))\")\n")
        script:write("if [ -n \"$PY_SITE\" ]; then\n")
        script:write("  for d in \"$PY_SITE\"/nvidia/*/lib \"$PY_SITE\"/nvidia/*/lib64; do\n")
        script:write("    if [ -d \"$d\" ]; then\n")
        script:write("      case \":$LD_LIBRARY_PATH:\" in\n")
        script:write("        *\":$d:\"*) ;;\n")
        script:write("        *) LD_LIBRARY_PATH=\"${LD_LIBRARY_PATH:+$LD_LIBRARY_PATH:}$d\" ;;\n")
        script:write("      esac\n")
        script:write("    fi\n")
        script:write("  done\n")
        script:write("  export LD_LIBRARY_PATH\n")
        script:write("fi\n")
        script:write("(\n")
        script:write('  "$PY" -u "$SEP" --list-devices-machine >"$OUT" 2>&1\n')
        script:write("  rc=$?\n")
        script:write('  if [ "$rc" -ne 0 ]; then "$PY" -u "$SEP" --list-devices >"$OUT" 2>&1; rc=$?; fi\n')
        script:write('  echo "$rc" > "$RCFILE"\n')
        script:write('  echo DONE > "$DONE"\n')
        script:write(") &\n")
        script:write('echo $! > "$PIDFILE"\n')
        script:close()

        os.execute("sh " .. C.quoteArg(launcherPath) .. " 2>/dev/null")
    end

    return true
end

local function extractCapabilityDeviceOutput(cap)
    if not (cap and cap.raw) then return "" end

    local kv = cap.kv or {}
    local backend = string.lower(tostring(kv.BACKEND or ""))
    local verification = string.lower(tostring(kv.VERIFICATION or ""))
    local driftDetected = string.lower(tostring(kv.RUNTIME_DRIFT_DETECTED or "")) == "yes"
    local rawLooksStale = driftDetected
        or backend == "cpu"
        or verification == "runtime_probe_failed"
        or verification == "probe_failed"

    local deviceOut = (not rawLooksStale) and cap.raw:match("DEVICES_OUTPUT_BEGIN\r?\n(.-)\r?\nDEVICES_OUTPUT_END") or nil
    if deviceOut and deviceOut ~= "" then
        return deviceOut
    end
    if (not rawLooksStale)
        and (cap.raw:find("STEMWERK_CUDA_DEVICE", 1, true)
        or cap.raw:find("STEMWERK_DML_DEVICE", 1, true)
        or cap.raw:find("STEMWERK_MPS_DEVICE", 1, true)
        or cap.raw:find("STEMWERK_DEVICE\t", 1, true)
        or cap.raw:find("STEMWERK_ENV_JSON ", 1, true)) then
        return cap.raw
    end

    local lines = {}
    local envJson = tostring(kv.ENV_JSON or "")
    local deviceNames = tostring(kv.DEVICE_NAMES or "")

    if envJson ~= "" then
        lines[#lines + 1] = "STEMWERK_ENV_JSON " .. envJson
    end

    lines[#lines + 1] = "STEMWERK_DEVICE\tauto\tAuto\tauto"
    lines[#lines + 1] = "STEMWERK_DEVICE\tcpu\tCPU\tcpu"

    local function addCsvDevices(prefix, idPrefix, fallbackLabel)
        local idx = 0
        for name in deviceNames:gmatch("[^,]+") do
            local trimmed = tostring(name):gsub("^%s+", ""):gsub("%s+$", "")
            if trimmed ~= "" then
                lines[#lines + 1] = prefix .. "\t" .. idPrefix .. tostring(idx) .. "\t" .. trimmed
                idx = idx + 1
            end
        end
        if idx == 0 then
            lines[#lines + 1] = prefix .. "\t" .. idPrefix .. "0\t" .. fallbackLabel
        end
    end

    if backend == "cuda" then
        addCsvDevices("STEMWERK_CUDA_DEVICE", "cuda:", "CUDA GPU 0")
    elseif backend == "directml" then
        addCsvDevices("STEMWERK_DML_DEVICE", "directml:", "DirectML GPU 0")
        lines[#lines + 1] = "STEMWERK_DML_ALIAS\tdirectml\tdirectml:0"
    elseif backend == "mps" then
        lines[#lines + 1] = "STEMWERK_MPS_DEVICE\tmps\tApple MPS"
    end

    return table.concat(lines, "\n")
end

function DEVICE_RUNTIME.pollRuntimeDeviceProbe()
    if not (RUNTIME_DEVICE_PROBE and RUNTIME_DEVICE_PROBE.active) then return false end

    local age = os.clock() - (RUNTIME_DEVICE_PROBE.startedAt or os.clock())
    if age > 90 then
        debugLog("Async device probe timed out after " .. tostring(age) .. "s")
        RUNTIME_DEVICE_PROBE.active = false
        DEVICE_RUNTIME.applyRuntimeDevicesFromParsed(nil, nil, os.time())
        return true
    end

    local df = io.open(RUNTIME_DEVICE_PROBE.doneFile, "r")
    if not df then return false end
    df:close()

    local out = ""
    local f = io.open(RUNTIME_DEVICE_PROBE.outFile, "r")
    if f then
        out = f:read("*a") or ""
        f:close()
    end

    local devices, envJson, skipNote = parseDeviceListFromPythonOutput(out)
    RUNTIME_DEVICE_SKIP_NOTE = skipNote
    if devices then
        writeSuccessfulDeviceProbeCache(out, os.time())
    end
    DEVICE_RUNTIME.applyRuntimeDevicesFromParsed(devices, envJson, os.time())
    RUNTIME_DEVICE_PROBE.active = false
    debugLog("=== Device probe: async done (devices=" .. tostring(RUNTIME_DEVICES and #RUNTIME_DEVICES or 0) .. ") ===")
    return true
end

function DEVICE_RUNTIME.applyFreshDeviceProbeCache(opts)
    local content, reason = readFreshDeviceProbeCache(os.time())
    if not content then
        debugLog("Device probe cache skipped reason=" .. tostring(reason))
        return false, reason
    end
    local devices, envJson, skipNote = parseDeviceListFromPythonOutput(content)
    if not devices then
        debugLog("Device probe cache skipped reason=parse_failed")
        return false, "parse_failed"
    end
    RUNTIME_DEVICE_SKIP_NOTE = skipNote
    DEVICE_RUNTIME.applyRuntimeDevicesFromParsed(devices, envJson, os.time(), opts)
    markDeviceUiSource("probe")
    debugLog("Device probe cache applied ttl_seconds=" .. tostring(DEVICE_PROBE_CACHE_TTL_SECONDS))
    return true, "fresh"
end

-- The list of the last check, also when it is older. The dialog shows it at once and still starts a
-- new check; nothing changes on screen unless that check finds something else.
function DEVICE_RUNTIME.applyLastKnownDevices()
    local content = readFreshDeviceProbeCache(os.time(), true)
    local devices, envJson, skipNote
    if content then devices, envJson, skipNote = parseDeviceListFromPythonOutput(content) end
    if not devices then return false end
    RUNTIME_DEVICE_SKIP_NOTE = skipNote
    DEVICE_RUNTIME.applyRuntimeDevicesFromParsed(devices, envJson, os.time(), { skipQuickBench = true })
    markDeviceUiSource("last_known")
    return true
end

-- Setup leaves a mark with its closing time. One check after it is enough: every later STEMwerk
-- window in the same REAPER session still sees that mark.
function DEVICE_RUNTIME.refreshDevicesAfterSetup(mark)
    local closedAt = tonumber(tostring(mark or ""):match("^(%d+)"))
    local content, _, checkedAt = readFreshDeviceProbeCache(os.time())
    if content and closedAt and checkedAt > closedAt then return false end
    return DEVICE_RUNTIME.startRuntimeDeviceProbeAsync(true)
end

-- Before a run. Asking PyTorch again takes seconds in which nothing seems to happen, so it is only
-- done when no recent check covers the chosen device. The worker checks the device itself as well
-- and refuses to continue on the CPU when a chosen graphics card is gone.
function DEVICE_RUNTIME.refreshRuntimeDevicesForRun(requestedDevice)
    local request = string.lower(tostring(requestedDevice or ""))
    if request == "cpu" then return false end
    if DEVICE_RUNTIME.applyFreshDeviceProbeCache({ skipQuickBench = true }) then
        if request == "" or request == "auto" then return false end
        for _, device in ipairs(RUNTIME_DEVICES or {}) do
            if string.lower(tostring(device.id or "")) == request then return false end
        end
    end
    DEVICE_RUNTIME.refreshRuntimeDevices(true)
    return true
end

function DEVICE_RUNTIME.refreshRuntimeDevices(force)
    force = force or false
    local now = os.time()
    if not force and RUNTIME_DEVICES and (now - (RUNTIME_DEVICE_LAST_PROBE or 0) < 10) then
        return
    end

    if not force and DEVICE_RUNTIME.applyCachedRuntimeDevices() then
        return
    end
    rememberEarlierChoice()

    debugLog("=== Device probe: refreshRuntimeDevices() ===")
    debugLog("  PYTHON_PATH=" .. tostring(PYTHON_PATH))
    debugLog("  SEPARATOR_SCRIPT=" .. tostring(SEPARATOR_SCRIPT))

    local devices, envJson = nil, nil
    local PROBE_TIMEOUT_MS = 30000

    function execCapture(cmd, timeoutMs)
        local rc, out = C.exec_capture(cmd, timeoutMs)
        out = out or ""
        debugLog("  probe execCapture rc=" .. tostring(rc) .. " outLen=" .. tostring(#out))
        if out ~= "" then
            return rc, out
        end
        if OS == "Windows" then return rc, out end
        local h = io.popen(cmd .. " 2>&1")
        if h then
            local content = h:read("*a") or ""
            local ok, _, code = h:close()
            if ok == true then
                rc = 0
            elseif type(code) == "number" then
                rc = code
            else
                rc = rc or -1
            end
            if content ~= "" then
                debugLog("  probe io.popen used (rc=" .. tostring(rc) .. " outLen=" .. tostring(#content) .. ")")
            end
            return rc, content
        end
        return rc, out
    end

    if not (C.quoteArg(PYTHON_PATH) and C.quoteArg(SEPARATOR_SCRIPT)) then
        RUNTIME_DEVICE_PROBE_DEBUG = "probe_command_invalid"
        return
    end
    local cmd1 = C.quoteArg(PYTHON_PATH) .. " -u " .. C.quoteArg(SEPARATOR_SCRIPT) .. " --list-devices-machine"
    debugLog("  probe cmd1=" .. cmd1)
    local rc1, out1 = execCapture(cmd1, PROBE_TIMEOUT_MS)
    if rc1 == 0 then
        if out1 and out1 ~= "" then
            local snippet = out1
            if #snippet > 900 then snippet = snippet:sub(1, 900) .. "\n...(truncated)..." end
            debugLog("  probe cmd1 output:\n" .. snippet)
        end
        devices, envJson, RUNTIME_DEVICE_SKIP_NOTE = parseDeviceListFromPythonOutput(out1)
        if devices then writeSuccessfulDeviceProbeCache(out1, now) end
        debugLog("  probe cmd1 parsed devices=" .. tostring(devices and #devices or 0))
    end
    if not devices then
        local cmd2 = C.quoteArg(PYTHON_PATH) .. " -u " .. C.quoteArg(SEPARATOR_SCRIPT) .. " --list-devices"
        debugLog("  probe cmd2=" .. cmd2)
        local rc2, out2 = execCapture(cmd2, PROBE_TIMEOUT_MS)
        if rc2 == 0 then
            if out2 and out2 ~= "" then
                local snippet = out2
                if #snippet > 900 then snippet = snippet:sub(1, 900) .. "\n...(truncated)..." end
                debugLog("  probe cmd2 output:\n" .. snippet)
            end
            devices, envJson, RUNTIME_DEVICE_SKIP_NOTE = parseDeviceListFromPythonOutput(out2)
            debugLog("  probe cmd2 parsed devices=" .. tostring(devices and #devices or 0))
        end
    end
    if not devices then
        local py = [[
import json, importlib.util, platform
env = {}
try:
    import torch
    env['torch'] = getattr(torch, '__version__', '')
    env['cuda_available'] = bool(torch.cuda.is_available())
    env['cuda_count'] = int(torch.cuda.device_count()) if env['cuda_available'] else 0
    env['cuda_names'] = [torch.cuda.get_device_name(i) for i in range(env['cuda_count'])] if env['cuda_available'] else []
    try:
        env['mps_available'] = bool(getattr(torch.backends, 'mps', None) is not None and torch.backends.mps.is_available())
    except Exception:
        env['mps_available'] = False
except Exception as e:
    env['torch_error'] = str(e)
    env['cuda_available'] = False
    env['cuda_count'] = 0
    env['cuda_names'] = []
    env['mps_available'] = False
env['directml_possible'] = importlib.util.find_spec('torch_directml') is not None
print('STEMWERK_ENV_JSON ' + json.dumps(env, ensure_ascii=False))
for i, n in enumerate(env.get('cuda_names', [])):
    print(f'STEMWERK_CUDA_DEVICE\tcuda:{i}\t{n}')
machine = platform.machine().lower()
if platform.system() == 'Darwin' and machine in ('arm64', 'aarch64') and env.get('mps_available'):
    print('STEMWERK_MPS_DEVICE\tmps\tApple MPS')
if env.get('directml_possible'):
    try:
        import torch_directml
        c = torch_directml.device_count()
        for i in range(c):
            print(f'STEMWERK_DML_DEVICE\tdirectml:{i}\tDirectML GPU {i}')
        if c == 1:
            print('STEMWERK_DML_ALIAS\tdirectml\tdirectml:0')
    except Exception:
        pass
]]
        local function getTempDirEarly()
            if OS == "Windows" then
                return os.getenv("TEMP") or os.getenv("TMP") or "C:\\Temp"
            end
            local flatpakTemp = C.getFlatpakTempBase()
            if flatpakTemp then return flatpakTemp end
            return os.getenv("TMPDIR") or "/tmp"
        end
        local function makeDirEarly(path)
            if type(path) ~= "string" or path == "" or path:find("%z") or path:find("[\r\n]") then return false end
            if directoryExists(path) then return true end
            if reaper and reaper.RecursiveCreateDirectory then
                local ok, result = pcall(reaper.RecursiveCreateDirectory, path, 0)
                return ok and type(result) == "number" and result > 0 and directoryExists(path)
            end
            if OS == "Windows" then return false end
            os.execute('mkdir -p "' .. path .. '" 2>/dev/null')
            return directoryExists(path)
        end
        local function uniqueProbeDir()
            local t = (reaper and reaper.time_precise) and reaper.time_precise() or os.clock() or 0
            local ms = math.floor(t * 1000)
            return getTempDirEarly() .. C.PATH_SEP .. "STEMwerk_probe_" .. tostring(os.time()) .. "_" .. tostring(ms)
        end

        local probeDir = uniqueProbeDir()
        if not makeDirEarly(probeDir) then
            RUNTIME_DEVICE_PROBE_DEBUG = "directory_creation_failed"
            RUNTIME_DEVICES = DEVICE_RUNTIME.runtimeDeviceSafeList()
            RUNTIME_DEVICE_NOTE_KEY = "device_note_probe_failed"
            return
        end
        local probePath = probeDir .. C.PATH_SEP .. "stemwerk_probe_devices.py"
        local f = io.open(probePath, "w")
        if f then
            f:write(py)
            f:close()
        end
        if not (C.quoteArg(PYTHON_PATH) and C.quoteArg(probePath)) then
            RUNTIME_DEVICE_PROBE_DEBUG = "probe_command_invalid"
            return
        end
        local cmd3 = C.quoteArg(PYTHON_PATH) .. " " .. C.quoteArg(probePath)
        debugLog("  probe cmd3=" .. cmd3)
        local rc3, out3 = execCapture(cmd3, PROBE_TIMEOUT_MS)
        if rc3 == 0 then
            if out3 and out3 ~= "" then
                local snippet = out3
                if #snippet > 900 then snippet = snippet:sub(1, 900) .. "\n...(truncated)..." end
                debugLog("  probe cmd3 output:\n" .. snippet)
            end
            devices, envJson, RUNTIME_DEVICE_SKIP_NOTE = parseDeviceListFromPythonOutput(out3)
            debugLog("  probe cmd3 parsed devices=" .. tostring(devices and #devices or 0))
        end
    end

    if not devices then
        debugLog("  probe FAILED -> safe device list (Auto/CPU)")
        RUNTIME_DEVICE_SKIP_NOTE = nil
        RUNTIME_DIRECTML_POSSIBLE = nil
        RUNTIME_CUDA_COUNT = nil
        RUNTIME_DEVICES = DEVICE_RUNTIME.runtimeDeviceSafeList()
        RUNTIME_DEVICE_NOTE_KEY = "device_note_probe_failed"
        RUNTIME_DEVICE_PROBE_DEBUG = "probe_failed"
        RUNTIME_DEVICE_LAST_PROBE = now
        if SETTINGS.device ~= "auto" and SETTINGS.device ~= "cpu" then
            SETTINGS.device = "auto"
            saveSettings()
        end
        return
    end

    local function hasId(list, id)
        for _, d in ipairs(list) do
            if d.id == id then return true end
        end
        return false
    end
    if not hasId(devices, "auto") then
        table.insert(devices, 1, { id = "auto", name = "Auto", type = "auto", desc = "" })
    end
    if not hasId(devices, "cpu") then
        table.insert(devices, 2, { id = "cpu", name = "CPU", type = "cpu", desc = "" })
    end

    RUNTIME_DEVICE_PROBE_DEBUG = "ok"

    local gpuOptionCount = 0
    for _, dev in ipairs(devices) do
        if isGpuLikeDevice(dev) then
            gpuOptionCount = gpuOptionCount + 1
        end
    end

    if OS ~= "Windows" then
        local filtered = {}
        for _, d in ipairs(devices) do
            if d.type ~= "directml" and not (d.id and d.id:match("^directml")) then
                filtered[#filtered + 1] = d
            end
        end
        devices = filtered
    end

    devices = filterExplicitMpsDevices(devices, envJson)

    local directmlPossible = envJsonBool(envJson, "directml_possible")
    if OS ~= "Windows" then
        directmlPossible = false
    end
    if directmlPossible == nil then
        for _, d in ipairs(devices) do
            if d.type == "directml" or (d.id and d.id:match("^directml")) then
                directmlPossible = true
                break
            end
        end
    end
    RUNTIME_DIRECTML_POSSIBLE = directmlPossible
    if envJson and envJson ~= "" then
        RUNTIME_CUDA_COUNT = tonumber(envJson:match('"cuda_count"%s*:%s*(%d+)')) or RUNTIME_CUDA_COUNT
    else
        RUNTIME_CUDA_COUNT = nil
    end

    for _, d in ipairs(devices) do
        d.fullName = d.name
        if isGpuLikeDevice(d) then
            d.uiName = buildRuntimeGpuUiLabel(d, gpuOptionCount)
        else
            d.uiName = DEVICE_RUNTIME.formatHardwareDisplayName(d.name)
        end
        if d.id == "auto" then
            d.descKey = "device_auto_desc"
        elseif d.id == "cpu" then
            d.descKey = "device_cpu_desc"
        elseif d.type == "cuda" then
            d.descKey = "device_cuda_desc"
        elseif d.type == "directml" then
            d.descKey = "device_directml_desc"
        elseif d.type == "mps" then
            d.descKey = "device_mps_desc"
            d.uiName = type(C.T) == "function" and (C.T("device_mps_label") or d.uiName) or d.uiName
        end
    end

    RUNTIME_DEVICES = devices
    RUNTIME_DEVICE_NOTE_KEY = buildDeviceNoteFromEnvJson(envJson, devices)
    RUNTIME_DEVICE_LAST_PROBE = now

    if SETTINGS.device == "mps" and not hasMpsDevice(RUNTIME_DEVICES) then
        SETTINGS.device = "cpu"
        saveSettings()
    end

    local ok = false
    for _, d in ipairs(RUNTIME_DEVICES) do
        if d.id == SETTINGS.device then ok = true break end
    end
    if not ok then
        SETTINGS.device = "auto"
        saveSettings()
    end
    DEVICE_RUNTIME.followChosenDevice(RUNTIME_DEVICES)
end

function DEVICE_RUNTIME.applyCachedRuntimeDevices(opts)
    if type(C.readCapabilities) ~= "function" then
        return false
    end
    local cap = C.readCapabilities()
    if not cap then
        return false
    end

    local cachedOut = extractCapabilityDeviceOutput(cap)
    if cachedOut == "" then
        return false
    end

    local devices, envJson, skipNote = parseDeviceListFromPythonOutput(cachedOut)
    if not devices then
        return false
    end

    local backendReason = cap.kv and cap.kv.BACKEND_REASON or ""
    local backendReasonLabel = formatBackendReasonForUi(backendReason)
    if backendReasonLabel ~= "" then
        local backendLabel = "Backend"
        if type(C.T) == "function" then
            backendLabel = C.T("backend_label") or backendLabel
        end
        skipNote = (skipNote and (skipNote .. "\n\n") or "") .. backendLabel .. ": " .. tostring(backendReasonLabel)
    end
    RUNTIME_DEVICE_SKIP_NOTE = skipNote
    DEVICE_RUNTIME.applyRuntimeDevicesFromParsed(devices, envJson, os.time(), opts)
    markDeviceUiSource("runtime_state")
    if cap.kv and cap.kv.PROFILE then
        debugLog("Capabilities profile=" .. tostring(cap.kv.PROFILE) .. " backend=" .. tostring(cap.kv.BACKEND))
    end
    return true
end

function DEVICE_RUNTIME.getTrustedWindowsRuntimeState()
    if OS ~= "Windows" or type(C.readCapabilities) ~= "function" then
        return nil
    end
    local cap = C.readCapabilities()
    if not (cap and type(cap.kv) == "table") then
        return nil
    end

    local function trimValue(v)
        return tostring(v or ""):gsub("^%s+", ""):gsub("%s+$", "")
    end
    local function lowerValue(v)
        return string.lower(trimValue(v))
    end

    local verification = lowerValue(cap.kv.VERIFICATION)
    local audioSeparator = lowerValue(cap.kv.AUDIO_SEPARATOR)
    local stemwerkCore = lowerValue(cap.kv.STEMWERK_CORE)
    local pythonPath = trimValue(cap.kv.PYTHON_PATH)
    local ffmpegPath = trimValue(cap.kv.FFMPEG_PATH)

    if verification ~= "ok" or audioSeparator ~= "ok" or stemwerkCore ~= "ok" then
        return nil
    end
    if pythonPath == "" or ffmpegPath == "" then
        return nil
    end
    if C.isAbsolutePath(pythonPath) and not C.fileExists(pythonPath) then
        return nil
    end
    if C.isAbsolutePath(ffmpegPath) and not C.fileExists(ffmpegPath) then
        return nil
    end

    return {
        pythonPath = pythonPath,
        ffmpegPath = ffmpegPath,
        backend = trimValue(cap.kv.BACKEND),
        profile = trimValue(cap.kv.PROFILE),
    }
end

function DEVICE_RUNTIME.applyTrustedWindowsRuntimeState(state)
    if not state then return false end
    if state.pythonPath and state.pythonPath ~= "" then
        PYTHON_PATH = state.pythonPath
    end
    if state.ffmpegPath and state.ffmpegPath ~= "" then
        FFMPEG_PATH = state.ffmpegPath
    end
    return true
end

-- The device argument of the worker. A chosen card goes with its identity ("cuda:1=..."), because
-- the list of devices here can be ten minutes old; the worker looks for that very card.
function DEVICE_RUNTIME.normalizeRequestedDeviceForRuntime(requestedDevice)
    local device = DEVICE_RUNTIME.presentDeviceNumber(requestedDevice)
    local id, name, identity = chosenDevice()
    if not isCard(device) or device == "mps" or not isCard(id) then return device end
    if identity == "" and cardModel(name) ~= "" then
        identity = "m" .. name:gsub(".", function(c) return string.format("%02x", c:byte()) end)
    end
    return identity ~= "" and (device .. "=" .. identity) or device
end

function DEVICE_RUNTIME.presentDeviceNumber(requestedDevice)
    local rawReq = tostring(requestedDevice or "auto")
    local req = rawReq:gsub("^%s+", ""):gsub("%s+$", ""):lower()
    if req == "" then return "auto" end
    local list = RUNTIME_DEVICES or C.DEVICES or {}
    local function hasId(id)
        for _, d in ipairs(list) do
            if tostring(d.id or "") == tostring(id or "") then
                return true
            end
        end
        return false
    end
    local function firstNumbered(prefix)
        for _, d in ipairs(list) do
            local id = tostring(d.id or "")
            if id:match("^" .. prefix .. ":%d+$") then
                return id
            end
        end
        return nil
    end

    if req == "mps" then
        -- Also when no list of devices was read yet: the worker checks MPS itself and refuses
        -- when it is not there. Answering "cpu" here ran a chosen MPS on the CPU without a word.
        return isAppleSiliconMpsPlatform() and "mps" or "cpu"
    end
    if req == "auto" or req == "cpu" then return req end

    if hasId(req) then
        return req
    end

    if req == "directml" then
        return firstNumbered("directml") or (hasId("directml") and "directml") or req
    end
    -- A number that is not in the list is passed on as it is: the worker refuses it.
    if req == "directml:0" then return hasId("directml") and "directml" or req end

    if req == "cuda" then
        return firstNumbered("cuda") or (hasId("cuda") and "cuda") or req
    end
    if req == "cuda:0" then return hasId("cuda") and "cuda" or req end

    return req
end

return DEVICE_RUNTIME
